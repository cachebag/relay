package store

import "testing"

// JobCapacity is the sandbox cap when there is one, the machine otherwise,
// and never more than the machine.
func TestJobCapacity(t *testing.T) {
	for _, c := range []struct {
		name     string
		n        Node
		cpus     int
		memBytes int64
	}{
		{"no cap", Node{CPUs: 8, MemBytes: 16}, 8, 16},
		{"half caps", Node{CPUs: 8, MemBytes: 16, JobCPUs: 4, JobMemBytes: 8}, 4, 8},
		{"cpu cap only", Node{CPUs: 8, MemBytes: 16, JobCPUs: 2}, 2, 16},
		{"cap over machine", Node{CPUs: 4, MemBytes: 8, JobCPUs: 16, JobMemBytes: 64}, 4, 8},
	} {
		cpus, mem := JobCapacity(c.n)
		if cpus != c.cpus || mem != c.memBytes {
			t.Errorf("%s: JobCapacity = %d, %d, want %d, %d", c.name, cpus, mem, c.cpus, c.memBytes)
		}
	}
}
