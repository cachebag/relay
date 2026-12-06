package scheduler

import (
	"context"
	"testing"

	"github.com/cachebag/relay/internal/store"
)

// A job that picked a machine runs there, even when a smaller or idler one
// would otherwise win.
func TestJobRunsOnPickedNode(t *testing.T) {
	js := resourceTick(t,
		[]store.Node{
			{ID: "mini", CPUs: 4, MemBytes: 8 * gb},
			{ID: "desktop", CPUs: 16, MemBytes: 64 * gb},
		},
		[]store.Job{{ID: "j", Command: []string{"x"}, Requires: store.Requires{NodeID: "desktop", MinCPUs: 2}}},
	)
	j, _ := js.Get(context.Background(), "j")
	if j.Status != store.JobAssigned || j.NodeID != "desktop" {
		t.Errorf("job is %s on %q, want assigned on desktop", j.Status, j.NodeID)
	}
}

// A picked machine that doesn't meet the job's other needs leaves it queued
// instead of sending it somewhere else.
func TestPickedNodeStillHasToFit(t *testing.T) {
	js := resourceTick(t,
		[]store.Node{
			{ID: "mini", CPUs: 4, MemBytes: 8 * gb},
			{ID: "desktop", CPUs: 16, MemBytes: 64 * gb},
		},
		[]store.Job{{ID: "j", Command: []string{"x"}, Requires: store.Requires{NodeID: "mini", MinCPUs: 8}}},
	)
	j, _ := js.Get(context.Background(), "j")
	if j.Status != store.JobQueued {
		t.Errorf("job is %s on %q, want queued", j.Status, j.NodeID)
	}
}

// A job that needs a GPU only goes to a machine that reported one.
func TestGPUJobGoesToGPUNode(t *testing.T) {
	js := resourceTick(t,
		[]store.Node{
			{ID: "mini", CPUs: 4, MemBytes: 8 * gb},
			{ID: "rig", CPUs: 16, MemBytes: 64 * gb, GPU: "NVIDIA GeForce RTX 3060"},
		},
		[]store.Job{{ID: "j", Command: []string{"train"}, Requires: store.Requires{GPU: true}}},
	)
	j, _ := js.Get(context.Background(), "j")
	if j.Status != store.JobAssigned || j.NodeID != "rig" {
		t.Errorf("job is %s on %q, want assigned on rig", j.Status, j.NodeID)
	}
}

func TestWaitReasonForPickedNodeAndGPU(t *testing.T) {
	nodes := []store.Node{
		{ID: "n1", Hostname: "mini", PoolID: "p"},
		{ID: "n2", Hostname: "rig", PoolID: "p", GPU: "NVIDIA GeForce RTX 3060"},
	}
	for _, c := range []struct {
		name string
		r    store.Requires
		want string
	}{
		{"gpu somewhere", store.Requires{GPU: true}, ""},
		{"picked node has no gpu", store.Requires{GPU: true, NodeID: "n1"}, "no machine has a GPU"},
		{"picked node is gone", store.Requires{NodeID: "n9"}, "machine n9 is not in this pool"},
		{"picked node fits", store.Requires{GPU: true, NodeID: "n2"}, ""},
	} {
		if got := NeverFits(store.Job{PoolID: "p", Requires: c.r}, nodes); got != c.want {
			t.Errorf("%s: NeverFits = %q, want %q", c.name, got, c.want)
		}
	}

	offline := func(store.Node) bool { return false }
	if got := whyNoFit(store.Job{PoolID: "p", Requires: store.Requires{NodeID: "n2"}}, nodes, offline); got != "rig is offline" {
		t.Errorf("offline picked node: %q", got)
	}
	if got := NeverFits(store.Job{PoolID: "p", Requires: store.Requires{GPU: true}}, nodes[:1]); got != "no machine has a GPU" {
		t.Errorf("no gpu in pool: %q", got)
	}
}
