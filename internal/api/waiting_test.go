package api

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/cachebag/relay/internal/store"
)

const gib = int64(1) << 30

// newSizedHandler is a handler whose test pool has the given machines,
// all online, and the given jobs.
func newSizedHandler(t *testing.T, nodes []store.Node, js ...store.Job) (http.Handler, store.JobStore) {
	t.Helper()
	ctx := context.Background()
	pools := store.NewMemPools()
	pool := createTestPool(t, pools)
	reg := store.NewMem()
	for _, n := range nodes {
		n.PoolID, n.LastSeen = pool.ID, time.Now().UTC()
		if err := reg.Upsert(ctx, n); err != nil {
			t.Fatal(err)
		}
	}
	jobs := store.NewMemJobs()
	for _, j := range js {
		j.PoolID = pool.ID
		if err := jobs.Create(ctx, j); err != nil {
			t.Fatal(err)
		}
	}
	return NewHandler(reg, pools, jobs, store.NewMemCredits(), testServer()), jobs
}

func getJob(t *testing.T, h http.Handler, id string) map[string]any {
	t.Helper()
	req := httptest.NewRequest(http.MethodGet, "/jobs/"+id, nil)
	req.Header.Set("Authorization", "Bearer test-token")
	rec := httptest.NewRecorder()
	h.ServeHTTP(rec, req)
	if rec.Code != http.StatusOK {
		t.Fatalf("GET /jobs/%s = %d %s", id, rec.Code, rec.Body)
	}
	var got map[string]any
	json.NewDecoder(rec.Body).Decode(&got)
	return got
}

// A queued job nothing fits says why; one that fits only waits its turn.
func TestQueuedJobSaysWhyItWaits(t *testing.T) {
	laptop := store.Node{ID: "n1", Hostname: "akrm-laptop", CPUs: 4, MemBytes: 8 * gib, JobCPUs: 2, JobMemBytes: 4 * gib}
	h, _ := newSizedHandler(t, []store.Node{laptop},
		store.Job{ID: "big", Status: store.JobQueued, Command: []string{"x"}, Requires: store.Requires{MinMemBytes: 8 * gib}},
		store.Job{ID: "small", Status: store.JobQueued, Command: []string{"x"}, Requires: store.Requires{MinMemBytes: 2 * gib}},
	)
	want := "no online machine gives a job 8 GB of memory (most: 4 GB of memory on akrm-laptop)"
	if got := getJob(t, h, "big")["waiting"]; got != want {
		t.Errorf("waiting = %q, want %q", got, want)
	}
	if got, ok := getJob(t, h, "small")["waiting"]; ok {
		t.Errorf("job that fits has waiting = %q", got)
	}
}

// Submitting a job no machine in the pool could ever run still queues it,
// with a warning saying why.
func TestSubmitWarnsWhenNothingCouldEverFit(t *testing.T) {
	h, _ := newSizedHandler(t, []store.Node{{ID: "n1", Hostname: "mini", OS: "linux", CPUs: 4, MemBytes: 8 * gib}})

	rec := postJob(h, `{"command":["x"],"submitter":"alice","requires":{"min_cpus":16}}`)
	if rec.Code != http.StatusCreated {
		t.Fatalf("POST /jobs = %d %s", rec.Code, rec.Body)
	}
	var created struct{ Status, Warning string }
	json.NewDecoder(rec.Body).Decode(&created)
	if created.Status != "queued" || !strings.Contains(created.Warning, "no machine gives a job 16 cores (most: 4 cores on mini)") {
		t.Errorf("created = %+v, want queued with a 16-core warning", created)
	}

	rec = postJob(h, `{"command":["x"],"submitter":"alice","requires":{"os":"windows"}}`)
	json.NewDecoder(rec.Body).Decode(&created)
	if created.Warning != "no windows machine" {
		t.Errorf("windows warning = %q", created.Warning)
	}

	rec = postJob(h, `{"command":["x"],"submitter":"alice","requires":{"min_cpus":2}}`)
	created.Warning = ""
	json.NewDecoder(rec.Body).Decode(&created)
	if created.Warning != "" {
		t.Errorf("job that fits got warning %q", created.Warning)
	}
}

// retries must be within the attempt cap, and a new job can't pick the
// machines it avoids.
func TestSubmitRetries(t *testing.T) {
	h, jobs := newLimitsHandler(t)
	if rec := postJob(h, `{"command":["x"],"submitter":"a","requires":{"retries":3}}`); rec.Code != http.StatusBadRequest {
		t.Errorf("retries 3 = %d, want 400", rec.Code)
	}
	rec := postJob(h, `{"command":["x"],"submitter":"a","requires":{"retries":2,"avoid_nodes":["n9"]}}`)
	if rec.Code != http.StatusCreated {
		t.Fatalf("retries 2 = %d %s", rec.Code, rec.Body)
	}
	var created struct{ ID string }
	json.NewDecoder(rec.Body).Decode(&created)
	j, _ := jobs.Get(context.Background(), created.ID)
	if j.Requires.Retries != 2 || len(j.Requires.AvoidNodes) != 0 {
		t.Errorf("requires = %+v, want retries 2 and no avoided nodes", j.Requires)
	}
}

// A job with retries left goes back in the queue after a failure, marked
// to avoid the machine it failed on, and isn't billed for that run.
func TestFailedJobWithRetriesIsRequeued(t *testing.T) {
	started := time.Now().UTC().Add(-time.Minute)
	h, jobs := newJobHandler(t, store.Job{
		ID: "j", Command: []string{"x"}, Status: store.JobRunning, NodeID: "n1",
		Attempts: 1, StartedAt: &started, Requires: store.Requires{Retries: 1},
	})
	if code := postResult(h, "j", `{"node_id":"n1","attempt":1,"exit_code":3,"stderr":"boom"}`); code != http.StatusNoContent {
		t.Fatalf("result = %d", code)
	}
	j, _ := jobs.Get(context.Background(), "j")
	if j.Status != store.JobQueued || j.NodeID != "" || !j.Requires.Avoids("n1") || j.FinishedAt != nil {
		t.Fatalf("after failure: status %s node %q avoid %v, want queued, no node, avoiding n1", j.Status, j.NodeID, j.Requires.AvoidNodes)
	}
	if j.Stderr != "boom" {
		t.Errorf("failed attempt's stderr = %q, want it kept until the next run", j.Stderr)
	}

	// The second run fails too, and with no retries left the job fails.
	j.Status, j.NodeID, j.Attempts = store.JobRunning, "n2", 2
	jobs.Update(context.Background(), j)
	postResult(h, "j", `{"node_id":"n2","attempt":2,"exit_code":3}`)
	j, _ = jobs.Get(context.Background(), "j")
	if j.Status != store.JobFailed {
		t.Errorf("after retries ran out: status %s, want failed", j.Status)
	}
}

// Without retries a failure is final, as before.
func TestFailedJobWithoutRetriesFails(t *testing.T) {
	h, jobs := newJobHandler(t, store.Job{ID: "j", Command: []string{"x"}, Status: store.JobRunning, NodeID: "n1", Attempts: 1})
	postResult(h, "j", `{"node_id":"n1","attempt":1,"exit_code":1}`)
	j, _ := jobs.Get(context.Background(), "j")
	if j.Status != store.JobFailed || len(j.Requires.AvoidNodes) != 0 {
		t.Errorf("status %s avoid %v, want failed with nothing avoided", j.Status, j.Requires.AvoidNodes)
	}
}
