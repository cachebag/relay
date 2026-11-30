package store

import (
	"context"
	"slices"
	"sort"
	"sync"
)

type MemJobs struct {
	mu   sync.RWMutex
	jobs map[string]Job
	// seq is each job's insertion position. Jobs are never removed, so the
	// map's length is the next position.
	seq map[string]int
}

func NewMemJobs() *MemJobs {
	return &MemJobs{jobs: make(map[string]Job), seq: make(map[string]int)}
}

// Create refuses an ID that already exists, so a caller that retries a
// submission can tell a duplicate from a fresh job instead of silently
// clobbering the original.
func (m *MemJobs) Create(_ context.Context, j Job) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	if _, ok := m.jobs[j.ID]; ok {
		return ErrExists
	}
	// Clone so the store owns its copy: Command is a slice, and without this the
	// caller keeps a reference into the stored job and can mutate it from outside.
	m.jobs[j.ID] = cloneJob(j)
	m.seq[j.ID] = len(m.seq)
	return nil
}

// cloneJob copies a job's slices so neither side can reach into the other.
func cloneJob(j Job) Job {
	j.Command = slices.Clone(j.Command)
	j.OutputFiles = slices.Clone(j.OutputFiles)
	return j
}

func (m *MemJobs) Get(_ context.Context, id string) (Job, error) {
	m.mu.RLock()
	defer m.mu.RUnlock()
	j, ok := m.jobs[id]
	if !ok {
		return Job{}, ErrNotFound
	}
	// Hand back a copy for the same reason Create takes one.
	return cloneJob(j), nil
}

func (m *MemJobs) List(_ context.Context) ([]Job, error) {
	m.mu.RLock()
	defer m.mu.RUnlock()
	out := make([]Job, 0, len(m.jobs))
	for _, j := range m.jobs {
		out = append(out, cloneJob(j))
	}
	// Map iteration order is randomized, so List must sort to keep the stable
	// ordering callers expect. Two jobs created in the same clock tick keep
	// the order they were created in, matching the SQLite store's rowid.
	sort.Slice(out, func(i, j int) bool {
		if out[i].CreatedAt.Equal(out[j].CreatedAt) {
			return m.seq[out[i].ID] < m.seq[out[j].ID]
		}
		return out[i].CreatedAt.Before(out[j].CreatedAt)
	})
	return out, nil
}

func (m *MemJobs) ListActive(ctx context.Context) ([]Job, error) {
	return m.filter(ctx, func(j Job) bool {
		return j.Status == JobQueued || j.Status == JobAssigned || j.Status == JobRunning
	})
}

func (m *MemJobs) ListPool(ctx context.Context, poolID string) ([]Job, error) {
	jobs, err := m.filter(ctx, func(j Job) bool { return j.PoolID == poolID })
	for i := range jobs {
		jobs[i].Stdout, jobs[i].Stderr = "", ""
	}
	return jobs, err
}

func (m *MemJobs) filter(ctx context.Context, keep func(Job) bool) ([]Job, error) {
	all, err := m.List(ctx)
	if err != nil {
		return nil, err
	}
	out := all[:0]
	for _, j := range all {
		if keep(j) {
			out = append(out, j)
		}
	}
	return out, nil
}

// Update refuses an ID that isn't there rather than creating it, so a stale
// caller updating a job that no longer exists gets an error instead of
// resurrecting a half-filled record.
func (m *MemJobs) Update(_ context.Context, j Job) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	if _, ok := m.jobs[j.ID]; !ok {
		return ErrNotFound
	}
	m.jobs[j.ID] = cloneJob(j)
	return nil
}
