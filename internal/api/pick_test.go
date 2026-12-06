package api

import (
	"context"
	"net/http"
	"strings"
	"testing"

	"github.com/cachebag/relay/internal/store"
)

// A job can pick the machine it runs on. The pick is refused when that
// machine isn't in the pool or can't meet what the job needs.
func TestSubmitPicksNode(t *testing.T) {
	h, jobs := newSizedHandler(t, []store.Node{
		{ID: "n1", Hostname: "mini", OS: "linux", CPUs: 4, MemBytes: 8 * gib},
		{ID: "n2", Hostname: "rig", OS: "linux", CPUs: 16, MemBytes: 64 * gib, GPU: "NVIDIA GeForce RTX 3060"},
	})

	rec := postJob(h, `{"command":["x"],"submitter":"a","requires":{"node_id":"n2","gpu":true}}`)
	if rec.Code != http.StatusCreated {
		t.Fatalf("pick rig = %d %s", rec.Code, rec.Body)
	}
	all, _ := jobs.List(context.Background())
	if len(all) != 1 || all[0].Requires.NodeID != "n2" || !all[0].Requires.GPU {
		t.Errorf("stored jobs = %+v, want one pinned to n2 with gpu", all)
	}

	for body, want := range map[string]string{
		`{"command":["x"],"submitter":"a","requires":{"node_id":"n1","gpu":true}}`:    "no machine has a GPU",
		`{"command":["x"],"submitter":"a","requires":{"node_id":"n1","min_cpus":8}}`:  "8 cores",
		`{"command":["x"],"submitter":"a","requires":{"node_id":"n9"}}`:               "machine n9 is not in this pool",
		`{"command":["x"],"submitter":"a","requires":{"node_id":"n1","os":"darwin"}}`: "no darwin machine",
	} {
		rec := postJob(h, body)
		if rec.Code != http.StatusBadRequest || !strings.Contains(rec.Body.String(), want) {
			t.Errorf("%s = %d %q, want 400 with %q", body, rec.Code, rec.Body, want)
		}
	}
}
