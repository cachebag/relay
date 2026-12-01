package agent

import (
	"path/filepath"
	"testing"

	"github.com/cachebag/relay/internal/store"
)

// A job carries its own out/ limit from relayd; a job from an older relayd
// falls back to the default.
func TestOutputLimit(t *testing.T) {
	if got := outputLimit(store.Job{Requires: store.Requires{MaxOutputBytes: 10 << 20}}); got != 10<<20 {
		t.Errorf("job limit = %d, want %d", got, 10<<20)
	}
	if got := outputLimit(store.Job{}); got != maxOutputBundleBytes {
		t.Errorf("no job limit = %d, want %d", got, maxOutputBundleBytes)
	}
}

// freeDisk measures the drive even when the jobs folder doesn't exist yet.
func TestFreeDiskOfMissingFolder(t *testing.T) {
	missing := filepath.Join(t.TempDir(), "relay", "jobs")
	if freeDisk(missing) <= 0 {
		t.Error("freeDisk of a folder that doesn't exist yet is 0")
	}
}

// UseSandbox reports the sandbox's per-job caps on the node it heartbeats.
func TestUseSandboxReportsJobCaps(t *testing.T) {
	a := New("http://scheduler", "tok", store.Node{ID: "n", CPUs: 8, MemBytes: 16 << 30})
	s := &Sandbox{}
	s.limits = Limits{CPUs: 4, MemBytes: 8 << 30}
	a.UseSandbox(s)
	if a.node.JobCPUs != 4 || a.node.JobMemBytes != 8<<30 {
		t.Errorf("node job caps = %d cores, %d bytes, want 4 cores, 8 GB", a.node.JobCPUs, a.node.JobMemBytes)
	}
}
