package scheduler

import (
	"fmt"
	"strings"
	"time"

	"github.com/cachebag/relay/internal/store"
)

// WaitReason says why queued job j isn't on a machine yet, looking at the
// nodes in its pool, such as "no online machine gives a job 8 GB of memory
// (most: 4 GB on akrm-laptop)". It is "" when an online machine fits, so
// the job is only waiting its turn.
func WaitReason(j store.Job, nodes []store.Node, now time.Time) string {
	return whyNoFit(j, nodes, func(n store.Node) bool { return store.Online(n, now) })
}

// NeverFits is WaitReason counting offline machines too: what stops every
// machine in the pool, online or not, from ever running j. "" when one
// could. relayd warns the submitter with it, since such a job waits until
// a bigger machine joins.
func NeverFits(j store.Job, nodes []store.Node) string {
	return whyNoFit(j, nodes, nil)
}

// whyNoFit walks the same checks as nodeFits, one at a time, and reports
// the first that leaves no machine, with the closest machine for scale.
// online is nil to count every machine.
func whyNoFit(j store.Job, nodes []store.Node, online func(store.Node) bool) string {
	var left []store.Node
	for _, n := range nodes {
		if n.PoolID == j.PoolID {
			left = append(left, n)
		}
	}
	if len(left) == 0 {
		return "no machines in this pool yet"
	}

	r := j.Requires
	if r.NodeID != "" {
		left = keep(left, func(n store.Node) bool { return n.ID == r.NodeID })
		if len(left) == 0 {
			return "machine " + r.NodeID + " is not in this pool"
		}
		if online != nil && !online(left[0]) {
			return name(left[0]) + " is offline"
		}
	}

	where := "machine"
	if online != nil {
		left = keep(left, online)
		if len(left) == 0 {
			return "no machine in this pool is online"
		}
		where = "online machine"
	}

	if r.OS != "" {
		left = keep(left, func(n store.Node) bool { return n.OS == r.OS })
		if len(left) == 0 {
			return "no " + strings.Replace(where, "machine", r.OS+" machine", 1)
		}
	}

	if r.GPU {
		left = keep(left, func(n store.Node) bool { return n.GPU != "" })
		if len(left) == 0 {
			return "no " + where + " has a GPU"
		}
	}

	cpus := func(n store.Node) int64 { c, _ := store.JobCapacity(n); return int64(c) }
	mem := func(n store.Node) int64 { _, m := store.JobCapacity(n); return m }
	disk := func(n store.Node) int64 { return n.DiskBytes }
	for _, c := range []struct {
		have     func(store.Node) int64
		min, max int64
		gives    string // "gives a job" or "has"
		unit     func(int64) string
	}{
		{cpus, int64(r.MinCPUs), int64(r.MaxCPUs), "gives a job", cores},
		{mem, r.MinMemBytes, r.MaxMemBytes, "gives a job", memory},
		{disk, r.MinDiskBytes, r.MaxDiskBytes, "has", freeDisk},
	} {
		if c.min > 0 {
			before := left
			left = keep(left, func(n store.Node) bool { return c.have(n) >= c.min })
			if len(left) == 0 {
				best := extreme(before, c.have, true)
				return fmt.Sprintf("no %s %s %s (most: %s on %s)",
					where, c.gives, c.unit(c.min), c.unit(c.have(best)), name(best))
			}
		}
		if c.max > 0 {
			before := left
			left = keep(left, func(n store.Node) bool { return c.have(n) <= c.max })
			if len(left) == 0 {
				least := extreme(before, c.have, false)
				return fmt.Sprintf("every %s %s more than %s (fewest: %s on %s)",
					where, c.gives, c.unit(c.max), c.unit(c.have(least)), name(least))
			}
		}
	}
	return ""
}

func keep(nodes []store.Node, ok func(store.Node) bool) []store.Node {
	var out []store.Node
	for _, n := range nodes {
		if ok(n) {
			out = append(out, n)
		}
	}
	return out
}

// extreme is the node with the most (or, with most false, the least) of
// have. nodes is never empty here.
func extreme(nodes []store.Node, have func(store.Node) int64, most bool) store.Node {
	best := nodes[0]
	for _, n := range nodes[1:] {
		if (most && have(n) > have(best)) || (!most && have(n) < have(best)) {
			best = n
		}
	}
	return best
}

func name(n store.Node) string {
	if n.Hostname != "" {
		return n.Hostname
	}
	return n.ID
}

func cores(n int64) string {
	if n == 1 {
		return "1 core"
	}
	return fmt.Sprintf("%d cores", n)
}

func memory(n int64) string { return gigabytes(n) + " of memory" }

func freeDisk(n int64) string {
	if n == 0 {
		return "unknown free disk"
	}
	return gigabytes(n) + " free disk"
}

// gigabytes writes n bytes as GB, with one decimal when it isn't whole.
func gigabytes(n int64) string {
	gb := fmt.Sprintf("%.1f", float64(n)/(1<<30))
	return strings.TrimSuffix(gb, ".0") + " GB"
}
