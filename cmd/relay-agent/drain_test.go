package main

import (
	"bytes"
	"context"
	"net/http"
	"os"
	"strings"
	"sync"
	"syscall"
	"testing"
	"time"

	"github.com/cachebag/relay/internal/agent"
)

type fakeDrain struct {
	mu        sync.Mutex
	asked     []agent.DrainMode
	acked     bool
	waiting   bool
	cancelled bool
	online    bool
	onAsk     func(f *fakeDrain, m agent.DrainMode)
}

func (f *fakeDrain) opts() drainOpts {
	return drainOpts{
		poll:        5 * time.Millisecond,
		ackWait:     200 * time.Millisecond,
		nowWait:     200 * time.Millisecond,
		onlineEvery: time.Hour,
		request: func(m agent.DrainMode) error {
			f.mu.Lock()
			defer f.mu.Unlock()
			f.asked = append(f.asked, m)
			f.waiting = true
			if f.onAsk != nil {
				f.onAsk(f, m)
			}
			return nil
		},
		state: func() (bool, bool) {
			f.mu.Lock()
			defer f.mu.Unlock()
			return f.acked, f.waiting
		},
		cancel: func() {
			f.mu.Lock()
			defer f.mu.Unlock()
			f.cancelled, f.waiting = true, false
		},
		online: func(context.Context) (bool, error) { return f.online, nil },
	}
}

func runDrain(t *testing.T, f *fakeDrain, interrupts chan os.Signal, deleteStatus int) (code int, out, errOut string, cleared bool) {
	t.Helper()
	srv := statusServer(t, deleteStatus)
	clear := func() ([]string, error) {
		cleared = true
		return []string{"/cache/relay/node-id"}, nil
	}
	if interrupts == nil {
		interrupts = make(chan os.Signal)
	}
	var o, e bytes.Buffer
	code = drain(context.Background(), srv.Client(), srv.URL, "tok", testNode, clear, interrupts, f.opts(), &o, &e)
	return code, o.String(), e.String(), cleared
}

func TestDrainWaitsForTheAgentToLeave(t *testing.T) {
	f := &fakeDrain{online: true}
	f.onAsk = func(f *fakeDrain, m agent.DrainMode) {
		f.acked = true
		go func() {
			time.Sleep(30 * time.Millisecond)
			f.mu.Lock()
			f.waiting = false
			f.mu.Unlock()
		}()
	}
	code, out, errOut, cleared := runDrain(t, f, nil, http.StatusInternalServerError)

	if code != 0 {
		t.Fatalf("exit code = %d, stderr: %s", code, errOut)
	}
	if len(f.asked) != 1 || f.asked[0] != agent.DrainFinish {
		t.Errorf("asked the agent for %v, want one DrainFinish", f.asked)
	}
	for _, want := range []string{"draining: rafael finishes its running job", "rafael left the pool", "removed /cache/relay/node-id"} {
		if !strings.Contains(out, want) {
			t.Errorf("stdout missing %q:\n%s", want, out)
		}
	}
	if !cleared {
		t.Error("local data wasn't cleared")
	}
}

func TestDrainWithNoAgentLeavesAtOnce(t *testing.T) {
	f := &fakeDrain{online: false}
	code, out, errOut, cleared := runDrain(t, f, nil, http.StatusNoContent)

	if code != 0 {
		t.Fatalf("exit code = %d, stderr: %s", code, errOut)
	}
	if len(f.asked) != 0 {
		t.Errorf("asked an agent that isn't running: %v", f.asked)
	}
	if !strings.Contains(out, "no relay-agent is running") || !strings.Contains(out, "rafael left the pool") || !cleared {
		t.Errorf("stdout:\n%s", out)
	}
}

func TestDrainSecondCtrlCLeavesNow(t *testing.T) {
	f := &fakeDrain{online: true}
	f.onAsk = func(f *fakeDrain, m agent.DrainMode) {
		f.acked = true
		if m == agent.DrainNow {
			f.waiting = false
		}
	}
	interrupts := make(chan os.Signal, 2)
	interrupts <- os.Interrupt
	interrupts <- syscall.SIGTERM
	code, out, errOut, _ := runDrain(t, f, interrupts, http.StatusInternalServerError)

	if code != 0 {
		t.Fatalf("exit code = %d, stderr: %s", code, errOut)
	}
	if len(f.asked) != 2 || f.asked[1] != agent.DrainNow {
		t.Errorf("asked the agent for %v, want DrainFinish then DrainNow", f.asked)
	}
	for _, want := range []string{"press Ctrl+C again to leave now", "leaving now; the job goes back in the queue", "rafael left the pool"} {
		if !strings.Contains(out, want) {
			t.Errorf("stdout missing %q:\n%s", want, out)
		}
	}
}

func TestDrainFallsBackWhenTheAgentDoesNotAnswer(t *testing.T) {
	f := &fakeDrain{online: true}
	code, out, errOut, _ := runDrain(t, f, nil, http.StatusNoContent)

	if code != 0 {
		t.Fatalf("exit code = %d, stderr: %s", code, errOut)
	}
	if !f.cancelled {
		t.Error("the unanswered request was left behind")
	}
	if !strings.Contains(errOut, "didn't answer the drain request") || !strings.Contains(out, "rafael left the pool") {
		t.Errorf("stdout:\n%s\nstderr:\n%s", out, errOut)
	}
}

func TestDrainLeavesFromHereWhenLeaveNowStalls(t *testing.T) {
	f := &fakeDrain{online: true}
	f.onAsk = func(f *fakeDrain, m agent.DrainMode) { f.acked = true }
	interrupts := make(chan os.Signal, 2)
	interrupts <- os.Interrupt
	interrupts <- os.Interrupt
	code, _, errOut, _ := runDrain(t, f, interrupts, http.StatusNoContent)

	if code != 0 || !f.cancelled || !strings.Contains(errOut, "didn't leave in time") {
		t.Errorf("code %d, cancelled %v, stderr:\n%s", code, f.cancelled, errOut)
	}
}

func TestDrainPassesSchedulerErrorsThrough(t *testing.T) {
	f := &fakeDrain{online: true}
	o := f.opts()
	o.online = func(context.Context) (bool, error) { return false, agent.ErrUnknownNode }
	srv := statusServer(t, http.StatusNotFound)
	var out, errOut bytes.Buffer
	code := drain(context.Background(), srv.Client(), srv.URL, "tok", testNode,
		func() ([]string, error) { return nil, nil }, make(chan os.Signal), o, &out, &errOut)
	if code != 1 || !strings.Contains(errOut.String(), "isn't in that pool") {
		t.Errorf("code %d, stderr:\n%s", code, errOut.String())
	}
}
