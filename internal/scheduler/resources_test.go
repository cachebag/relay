package scheduler

import (
	"context"
	"testing"
	"time"

	"github.com/cachebag/relay/internal/store"
)

const gb = int64(1) << 30

// A node fits when each of its CPUs, memory and free disk is inside the
// job's range, and 0 on either end of a range means no limit.
func TestFitsResources(t *testing.T) {
	node := store.Node{CPUs: 8, MemBytes: 16 * gb, DiskBytes: 100 * gb}
	for _, c := range []struct {
		name string
		r    store.Requires
		want bool
	}{
		{"no ranges", store.Requires{}, true},
		{"enough cpus", store.Requires{MinCPUs: 8}, true},
		{"too few cpus", store.Requires{MinCPUs: 12}, false},
		{"cpus inside range", store.Requires{MinCPUs: 4, MaxCPUs: 8}, true},
		{"too many cpus", store.Requires{MaxCPUs: 4}, false},
		{"enough memory", store.Requires{MinMemBytes: 16 * gb}, true},
		{"too little memory", store.Requires{MinMemBytes: 32 * gb}, false},
		{"too much memory", store.Requires{MaxMemBytes: 8 * gb}, false},
		{"enough disk", store.Requires{MinDiskBytes: 50 * gb}, true},
		{"too little disk", store.Requires{MinDiskBytes: 200 * gb}, false},
		{"all three fit", store.Requires{MinCPUs: 2, MinMemBytes: 4 * gb, MinDiskBytes: 10 * gb}, true},
	} {
		if got := fitsResources(node, c.r); got != c.want {
			t.Errorf("%s: fitsResources = %v, want %v", c.name, got, c.want)
		}
	}

	// An older agent that reports no disk can't promise disk space.
	if fitsResources(store.Node{CPUs: 8}, store.Requires{MinDiskBytes: 1}) {
		t.Error("node with unknown disk fits a disk minimum")
	}
}

// smallestNodes keeps the machines with the fewest CPUs, then the least
// memory, and keeps ties so they can take turns.
func TestSmallestNodes(t *testing.T) {
	nodes := []store.Node{
		{ID: "big", CPUs: 16, MemBytes: 64 * gb},
		{ID: "small-a", CPUs: 4, MemBytes: 8 * gb},
		{ID: "small-more-mem", CPUs: 4, MemBytes: 16 * gb},
		{ID: "small-b", CPUs: 4, MemBytes: 8 * gb},
	}
	got := smallestNodes(nodes)
	if len(got) != 2 || got[0].ID != "small-a" || got[1].ID != "small-b" {
		t.Errorf("smallestNodes = %v, want small-a and small-b", ids(got))
	}
}

func ids(nodes []store.Node) []string {
	out := make([]string, len(nodes))
	for i, n := range nodes {
		out[i] = n.ID
	}
	return out
}

// resourceTick runs one tick over nodes and jobs and returns the job store.
func resourceTick(t *testing.T, nodes []store.Node, jobs []store.Job) store.JobStore {
	t.Helper()
	ctx := context.Background()
	now := time.Now().UTC()
	reg := store.NewMem()
	for _, n := range nodes {
		n.PoolID, n.LastSeen = "pool-a", now
		if err := reg.Upsert(ctx, n); err != nil {
			t.Fatal(err)
		}
	}
	js := store.NewMemJobs()
	for _, j := range jobs {
		j.PoolID, j.Status, j.CreatedAt = "pool-a", store.JobQueued, now
		if err := js.Create(ctx, j); err != nil {
			t.Fatal(err)
		}
	}
	s := New(reg, js, nil)
	s.started = now.Add(-store.NodeTimeout)
	if err := s.Tick(ctx, now); err != nil {
		t.Fatal(err)
	}
	return js
}

// A job asking for 4 cores and 8 GB goes to the smallest machine that has
// them, not the laptop that's too small or the big desktop.
func TestJobGoesToSmallestNodeThatFits(t *testing.T) {
	js := resourceTick(t,
		[]store.Node{
			{ID: "laptop", CPUs: 2, MemBytes: 4 * gb, DiskBytes: 50 * gb},
			{ID: "desktop", CPUs: 16, MemBytes: 64 * gb, DiskBytes: 500 * gb},
			{ID: "mini", CPUs: 4, MemBytes: 8 * gb, DiskBytes: 100 * gb},
		},
		[]store.Job{{ID: "j", Command: []string{"crunch"}, Requires: store.Requires{MinCPUs: 4, MinMemBytes: 8 * gb}}},
	)
	j, _ := js.Get(context.Background(), "j")
	if j.Status != store.JobAssigned || j.NodeID != "mini" {
		t.Errorf("job is %s on %q, want assigned on mini", j.Status, j.NodeID)
	}
}

// A max keeps a job off machines that are too big.
func TestJobMaxKeepsItOffBigNodes(t *testing.T) {
	js := resourceTick(t,
		[]store.Node{
			{ID: "desktop", CPUs: 16, MemBytes: 64 * gb},
			{ID: "laptop", CPUs: 4, MemBytes: 8 * gb},
		},
		[]store.Job{{ID: "j", Command: []string{"crunch"}, Requires: store.Requires{MaxCPUs: 8}}},
	)
	j, _ := js.Get(context.Background(), "j")
	if j.NodeID != "laptop" {
		t.Errorf("job is on %q, want laptop", j.NodeID)
	}
}

// When no online node fits, the job waits in the queue without using up
// an attempt.
func TestJobWaitsWhenNoNodeFits(t *testing.T) {
	js := resourceTick(t,
		[]store.Node{{ID: "laptop", CPUs: 2, MemBytes: 4 * gb, DiskBytes: 50 * gb}},
		[]store.Job{{ID: "j", Command: []string{"crunch"}, Requires: store.Requires{MinMemBytes: 32 * gb}}},
	)
	j, _ := js.Get(context.Background(), "j")
	if j.Status != store.JobQueued || j.NodeID != "" || j.Attempts != 0 {
		t.Errorf("job is %s on %q (attempt %d), want queued with no node", j.Status, j.NodeID, j.Attempts)
	}
}

// A sandboxed node is matched on what one job gets there, not the whole
// machine: an 8-core node that caps jobs at 4 can't take an 8-core job.
func TestSandboxCapsCountForMatching(t *testing.T) {
	capped := store.Node{CPUs: 8, MemBytes: 16 * gb, JobCPUs: 4, JobMemBytes: 8 * gb}
	if fitsResources(capped, store.Requires{MinCPUs: 8}) {
		t.Error("8-core job fits a node that caps jobs at 4 cores")
	}
	if fitsResources(capped, store.Requires{MinMemBytes: 12 * gb}) {
		t.Error("12 GB job fits a node that caps jobs at 8 GB")
	}
	if !fitsResources(capped, store.Requires{MinCPUs: 4, MinMemBytes: 8 * gb}) {
		t.Error("4-core 8 GB job doesn't fit a node that gives jobs exactly that")
	}

	js := resourceTick(t,
		[]store.Node{
			{ID: "capped-big", CPUs: 16, MemBytes: 32 * gb, JobCPUs: 8, JobMemBytes: 16 * gb},
			{ID: "uncapped", CPUs: 12, MemBytes: 24 * gb},
		},
		[]store.Job{{ID: "j", Command: []string{"crunch"}, Requires: store.Requires{MinCPUs: 10}}},
	)
	j, _ := js.Get(context.Background(), "j")
	if j.NodeID != "uncapped" {
		t.Errorf("job is on %q, want uncapped (capped-big only gives a job 8 cores)", j.NodeID)
	}
}

// WaitReason names the first check no online machine passes, with the
// closest machine for scale.
func TestWaitReason(t *testing.T) {
	now := time.Now().UTC()
	on := func(n store.Node) store.Node { n.PoolID, n.LastSeen = "p", now; return n }
	off := func(n store.Node) store.Node { n.PoolID, n.LastSeen = "p", now.Add(-time.Hour); return n }
	nodes := []store.Node{
		on(store.Node{ID: "a", Hostname: "laptop", OS: "linux", CPUs: 4, MemBytes: 8 * gb, DiskBytes: 30 * gb}),
		on(store.Node{ID: "b", Hostname: "desk", OS: "linux", CPUs: 16, MemBytes: 32 * gb, JobCPUs: 8, JobMemBytes: 16 * gb, DiskBytes: 200 * gb}),
		off(store.Node{ID: "c", Hostname: "server", OS: "linux", CPUs: 64, MemBytes: 256 * gb, DiskBytes: 2000 * gb}),
		{ID: "x", Hostname: "elsewhere", PoolID: "other", LastSeen: now, CPUs: 128, MemBytes: 512 * gb},
	}
	job := func(r store.Requires) store.Job { return store.Job{PoolID: "p", Requires: r} }
	for _, c := range []struct {
		name string
		r    store.Requires
		want string
	}{
		{"fits", store.Requires{MinCPUs: 8}, ""},
		{"os", store.Requires{OS: "windows"}, "no online windows machine"},
		{"cpus after sandbox cap", store.Requires{MinCPUs: 12}, "no online machine gives a job 12 cores (most: 8 cores on desk)"},
		{"memory", store.Requires{MinMemBytes: 20 * gb}, "no online machine gives a job 20 GB of memory (most: 16 GB of memory on desk)"},
		{"disk", store.Requires{MinDiskBytes: 500 * gb}, "no online machine has 500 GB free disk (most: 200 GB free disk on desk)"},
		{"max", store.Requires{MaxCPUs: 2}, "every online machine gives a job more than 2 cores (fewest: 4 cores on laptop)"},
		{"cpus pass, memory after them", store.Requires{MinCPUs: 4, MaxCPUs: 4, MinMemBytes: 10 * gb}, "no online machine gives a job 10 GB of memory (most: 8 GB of memory on laptop)"},
	} {
		if got := WaitReason(job(c.r), nodes, now); got != c.want {
			t.Errorf("%s: WaitReason = %q, want %q", c.name, got, c.want)
		}
	}

	// Offline machines count for NeverFits but not for WaitReason.
	big := job(store.Requires{MinCPUs: 32})
	if got := NeverFits(big, nodes); got != "" {
		t.Errorf("NeverFits with an offline 64-core machine = %q, want \"\"", got)
	}
	if got := WaitReason(big, nodes, now); got == "" {
		t.Error("WaitReason with only an offline machine big enough is empty")
	}

	if got := WaitReason(store.Job{PoolID: "empty"}, nodes, now); got != "no machines in this pool yet" {
		t.Errorf("empty pool: %q", got)
	}
	if got := WaitReason(job(store.Requires{}), []store.Node{off(store.Node{ID: "c"})}, now); got != "no machine in this pool is online" {
		t.Errorf("all offline: %q", got)
	}
}

// A retry goes to a machine the job hasn't failed on, and back to one only
// when nothing else fits.
func TestRetryPrefersAnotherMachine(t *testing.T) {
	js := resourceTick(t,
		[]store.Node{{ID: "bad", CPUs: 4}, {ID: "good", CPUs: 16}},
		[]store.Job{{ID: "j", Command: []string{"x"}, Attempts: 1, Requires: store.Requires{Retries: 1, AvoidNodes: []string{"bad"}}}},
	)
	j, _ := js.Get(context.Background(), "j")
	if j.NodeID != "good" {
		t.Errorf("retry went to %q, want good", j.NodeID)
	}

	js = resourceTick(t,
		[]store.Node{{ID: "only", CPUs: 4}},
		[]store.Job{{ID: "j", Command: []string{"x"}, Attempts: 1, Requires: store.Requires{Retries: 1, AvoidNodes: []string{"only"}}}},
	)
	j, _ = js.Get(context.Background(), "j")
	if j.NodeID != "only" {
		t.Errorf("with one machine the retry went to %q, want only", j.NodeID)
	}
}

// A job lost when its machine goes offline avoids that machine next time.
func TestLostJobAvoidsItsMachine(t *testing.T) {
	ctx := context.Background()
	now := time.Now().UTC()
	reg := store.NewMem()
	reg.Upsert(ctx, store.Node{ID: "gone", PoolID: "pool-a", LastSeen: now.Add(-time.Hour)})
	js := store.NewMemJobs()
	js.Create(ctx, store.Job{ID: "j", PoolID: "pool-a", Command: []string{"x"}, Status: store.JobRunning, NodeID: "gone", Attempts: 1, CreatedAt: now})
	s := New(reg, js, nil)
	s.started = now.Add(-2 * store.NodeTimeout)
	if err := s.Tick(ctx, now); err != nil {
		t.Fatal(err)
	}
	j, _ := js.Get(ctx, "j")
	if j.Status != store.JobQueued || !j.Requires.Avoids("gone") {
		t.Errorf("lost job: status %s avoid %v, want queued avoiding gone", j.Status, j.Requires.AvoidNodes)
	}
}
