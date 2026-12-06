package agent

import (
	"context"
	"errors"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/cachebag/relay/internal/store"
)

type drainServer struct {
	*httptest.Server
	mu       sync.Mutex
	requests []string
	handed   atomic.Bool
}

func newDrainServer(t *testing.T) *drainServer {
	t.Helper()
	s := &drainServer{}
	s.Server = httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		s.mu.Lock()
		s.requests = append(s.requests, r.Method+" "+r.URL.Path)
		s.mu.Unlock()
		if r.URL.Path == "/nodes/n1/jobs/next" && s.handed.CompareAndSwap(false, true) {
			w.Header().Set("Content-Type", "application/json")
			w.Write([]byte(`{"id":"job1","command":["sleep","60"],"status":"running","node_id":"n1","attempts":1}`))
			return
		}
		w.WriteHeader(http.StatusNoContent)
	}))
	t.Cleanup(s.Close)
	return s
}

func (s *drainServer) log() []string {
	s.mu.Lock()
	defer s.mu.Unlock()
	out := s.requests
	s.requests = nil
	return out
}

func newDrainAgent(t *testing.T, s *drainServer) (a *Agent, dir string, started, release chan struct{}) {
	t.Helper()
	dir = t.TempDir()
	a = newAgent(s.URL, "tok", store.Node{ID: "n1", Hostname: "n1"}, dir)
	a.client = s.Client()
	started, release = make(chan struct{}), make(chan struct{})
	a.run = func(ctx context.Context, argv []string, d string) Result {
		close(started)
		select {
		case <-release:
			return Result{ExitCode: 0, Stdout: "done\n"}
		case <-ctx.Done():
			return Result{ExitCode: -1}
		}
	}
	return a, dir, started, release
}

func finishJob(a *Agent, release chan struct{}) {
	close(release)
	a.wg.Wait()
}

func waitIdle(t *testing.T, a *Agent) {
	t.Helper()
	deadline := time.Now().Add(5 * time.Second)
	for a.busy.Load() {
		if time.Now().After(deadline) {
			t.Fatal("job never finished")
		}
		time.Sleep(5 * time.Millisecond)
	}
}

func TestDrainFinishesTheRunningJobFirst(t *testing.T) {
	s := newDrainServer(t)
	a, dir, started, release := newDrainAgent(t, s)
	ctx := context.Background()

	a.Tick(ctx)
	<-started
	if err := requestDrain(dir, "tok", DrainFinish); err != nil {
		t.Fatal(err)
	}
	s.log()

	a.Tick(ctx)
	if got := s.log(); len(got) != 1 || got[0] != "POST /nodes/heartbeat" {
		t.Fatalf("while draining with a job running, requests = %v, want only a heartbeat", got)
	}
	if acked, _ := drainState(dir, "tok"); !acked {
		t.Error("the drain request wasn't acknowledged")
	}

	close(release)
	waitIdle(t, a)
	a.Tick(ctx)

	got := s.log()
	want := []string{"POST /jobs/job1/result", "DELETE /nodes/n1"}
	if strings.Join(got, ", ") != strings.Join(want, ", ") {
		t.Fatalf("after the job finished, requests = %v, want %v", got, want)
	}
	if !a.left {
		t.Error("agent didn't mark itself as having left")
	}
	if _, waiting := drainState(dir, "tok"); waiting {
		t.Error("the drain request is still there after leaving")
	}
}

func TestDrainWithNoJobOnlyDeletes(t *testing.T) {
	s := newDrainServer(t)
	a, dir, _, _ := newDrainAgent(t, s)

	if err := requestDrain(dir, "tok", DrainFinish); err != nil {
		t.Fatal(err)
	}
	a.Tick(context.Background())

	if got := s.log(); len(got) != 1 || got[0] != "DELETE /nodes/n1" {
		t.Fatalf("requests = %v, want only DELETE /nodes/n1", got)
	}
	if !a.left {
		t.Error("agent didn't mark itself as having left")
	}
}

func TestDrainNowDeletesImmediately(t *testing.T) {
	s := newDrainServer(t)
	a, dir, started, release := newDrainAgent(t, s)
	defer finishJob(a, release)
	ctx := context.Background()

	a.Tick(ctx)
	<-started
	requestDrain(dir, "tok", DrainFinish)
	a.Tick(ctx)
	s.log()

	requestDrain(dir, "tok", DrainNow)
	a.Tick(ctx)

	if got := s.log(); len(got) != 1 || got[0] != "DELETE /nodes/n1" {
		t.Fatalf("after leave now, requests = %v, want only DELETE /nodes/n1", got)
	}
	if !a.left {
		t.Error("agent didn't mark itself as having left")
	}
}

func TestRunReturnsErrLeftOnDrain(t *testing.T) {
	s := newDrainServer(t)
	a, dir, started, release := newDrainAgent(t, s)
	defer close(release)

	done := make(chan error, 1)
	go func() { done <- a.Run(context.Background(), time.Hour) }()
	<-started
	requestDrain(dir, "tok", DrainNow)

	select {
	case err := <-done:
		if !errors.Is(err, ErrLeft) {
			t.Fatalf("Run returned %v, want ErrLeft", err)
		}
	case <-time.After(5 * time.Second):
		t.Fatal("Run didn't notice the drain request")
	}
	for _, r := range s.log() {
		if strings.HasSuffix(r, "/result") {
			t.Errorf("the job was reported after leaving now: %v", r)
		}
	}
}

func TestDrainIsPerPool(t *testing.T) {
	s := newDrainServer(t)
	a, dir, _, release := newDrainAgent(t, s)
	defer finishJob(a, release)

	requestDrain(dir, "other-pool-token", DrainFinish)
	a.Tick(context.Background())

	got := s.log()
	for _, r := range got {
		if strings.HasPrefix(r, "DELETE") {
			t.Fatalf("agent left for another pool's drain request: %v", got)
		}
	}
	if a.draining || a.left {
		t.Error("agent started draining for another pool's request")
	}
}

func TestDrainSendsAPendingResultFirst(t *testing.T) {
	s := newDrainServer(t)
	a, dir, _, _ := newDrainAgent(t, s)
	a.setPending(pending{JobID: "job0", Attempt: 1, Result: Result{ExitCode: 0}})

	requestDrain(dir, "tok", DrainFinish)
	a.Tick(context.Background())

	got := s.log()
	want := []string{"POST /jobs/job0/result", "DELETE /nodes/n1"}
	if strings.Join(got, ", ") != strings.Join(want, ", ") {
		t.Fatalf("requests = %v, want %v", got, want)
	}
}

func TestNodeOnline(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("Authorization") != "Bearer tok" {
			http.Error(w, "invalid pool token", http.StatusForbidden)
			return
		}
		w.Write([]byte(`[{"id":"on","status":"online"},{"id":"off","status":"offline"}]`))
	}))
	defer srv.Close()
	ctx := context.Background()

	if on, err := NodeOnline(ctx, srv.Client(), srv.URL, "on", "tok"); err != nil || !on {
		t.Errorf("online node: %v, %v", on, err)
	}
	if on, err := NodeOnline(ctx, srv.Client(), srv.URL, "off", "tok"); err != nil || on {
		t.Errorf("offline node: %v, %v", on, err)
	}
	if _, err := NodeOnline(ctx, srv.Client(), srv.URL, "gone", "tok"); !errors.Is(err, ErrUnknownNode) {
		t.Errorf("unknown node: %v, want ErrUnknownNode", err)
	}
	if _, err := NodeOnline(ctx, srv.Client(), srv.URL, "on", "bad"); !errors.Is(err, ErrNotInPool) {
		t.Errorf("bad token: %v, want ErrNotInPool", err)
	}
}

func TestDrainStopFinishesWithoutLeaving(t *testing.T) {
	s := newDrainServer(t)
	a, dir, started, release := newDrainAgent(t, s)
	ctx := context.Background()

	a.Tick(ctx)
	<-started
	requestDrain(dir, "tok", DrainStop)
	s.log()
	a.Tick(ctx)
	if got := s.log(); len(got) != 1 || got[0] != "POST /nodes/heartbeat" {
		t.Fatalf("while the job runs, requests = %v, want only a heartbeat", got)
	}

	close(release)
	waitIdle(t, a)
	a.Tick(ctx)

	got := s.log()
	if len(got) != 1 || got[0] != "POST /jobs/job1/result" {
		t.Fatalf("after the job, requests = %v, want only its result", got)
	}
	if !a.drainStopped || a.left {
		t.Errorf("drainStopped %v, left %v, want stopped without leaving", a.drainStopped, a.left)
	}
	if acked, waiting := drainState(dir, "tok"); acked || waiting {
		t.Error("the stop request is still there after stopping")
	}
}

func TestRunReturnsErrDrainStopped(t *testing.T) {
	s := newDrainServer(t)
	a, dir, started, release := newDrainAgent(t, s)

	done := make(chan error, 1)
	go func() { done <- a.Run(context.Background(), time.Hour) }()
	<-started
	requestDrain(dir, "tok", DrainStop)
	close(release)

	select {
	case err := <-done:
		if !errors.Is(err, ErrDrainStopped) {
			t.Fatalf("Run returned %v, want ErrDrainStopped", err)
		}
	case <-time.After(5 * time.Second):
		t.Fatal("Run didn't stop after the job")
	}
	for _, r := range s.log() {
		if strings.HasPrefix(r, "DELETE") {
			t.Errorf("stop --drain left the pool: %v", r)
		}
	}
}
