package store

import (
	"context"
	"errors"
	"time"
)

// Sentinel errors every backend returns, so callers can use errors.Is instead
// of matching on driver-specific error text.
var (
	ErrNotFound     = errors.New("not found")
	ErrExists       = errors.New("already exists")
	ErrPoolConflict = errors.New("node ID belongs to a different pool")
)

// Node is a single machine known to the control plane. The JSON tags are part
// of the wire format the agents and the API share, so renaming a field here is
// a breaking change for anything already on the network.
type Node struct {
	ID       string    `json:"id"`
	PoolID   string    `json:"pool_id"`
	Owner    string    `json:"owner"`
	Hostname string    `json:"hostname"`
	OS       string    `json:"os"`
	Arch     string    `json:"arch"`
	CPUs     int       `json:"cpus"`
	MemBytes int64     `json:"mem_bytes"`
	LastSeen time.Time `json:"last_seen"`
	// Sandbox is whether the node runs jobs inside a sandbox.
	Sandbox bool `json:"sandbox"`
	// DiskBytes is the free space where the agent unpacks jobs, refreshed
	// on every heartbeat. 0 from an agent too old to report it.
	DiskBytes int64 `json:"disk_bytes"`
	// JobCPUs and JobMemBytes are the most one job gets on this node, when
	// the sandbox caps it (half the machine by default). 0 means no cap, so
	// a job can use all of CPUs and MemBytes.
	JobCPUs     int   `json:"job_cpus,omitempty"`
	JobMemBytes int64 `json:"job_mem_bytes,omitempty"`
	// GPU names the node's graphics cards, comma separated. Empty when it
	// has none the agent could find, or from an agent too old to look.
	GPU string `json:"gpu,omitempty"`
}

// JobCapacity is the CPUs and memory one job can actually use on n: the
// sandbox caps when it has them, the whole machine otherwise.
func JobCapacity(n Node) (cpus int, memBytes int64) {
	cpus, memBytes = n.CPUs, n.MemBytes
	if n.JobCPUs > 0 && n.JobCPUs < cpus {
		cpus = n.JobCPUs
	}
	if n.JobMemBytes > 0 && n.JobMemBytes < memBytes {
		memBytes = n.JobMemBytes
	}
	return cpus, memBytes
}

// NodeTimeout is how long a node may go without a heartbeat before it is
// treated as offline. It lives here rather than in the scheduler so every
// caller (scheduler, API, tests) shares one definition of "online".
const NodeTimeout = 30 * time.Second

// Online reports whether n has heartbeated within NodeTimeout of now.
func Online(n Node, now time.Time) bool {
	return now.Sub(n.LastSeen) < NodeTimeout
}

// Registry is the storage contract every backend implements: Mem here, SQLite
// next. Keeping it this narrow means callers never depend on which one
// they got, and the shared test in registry_test.go can exercise any of them.
//
// Implementations must satisfy the guarantees the callers rely on:
//   - Upsert keys on Node.ID, so re-registering an existing node in the same
//     pool overwrites its record rather than adding a duplicate.
//   - Upsert refuses to change a node's pool.
//   - List returns a stable ordering, so repeated calls don't shuffle output.
//   - Delete returns ErrNotFound if no node has that ID.
//
// ctx is part of the signature for backends that do real I/O; Mem ignores it.
type Registry interface {
	Upsert(ctx context.Context, n Node) error
	List(ctx context.Context) ([]Node, error)
	Delete(ctx context.Context, id string) error
}
