package store

import (
	"context"
	"errors"
	"path/filepath"
	"slices"
	"testing"
	"time"
)

func testJobRoundTrip(t *testing.T, js JobStore) {
	t.Helper()
	ctx := context.Background()

	j := Job{
		ID:        NewID(),
		Command:   []string{"echo", "hello"},
		Requires:  Requires{OS: "linux"},
		Status:    JobQueued,
		PoolID:    "pool-a",
		Submitter: "alice",
		CreatedAt: time.Now().UTC().Truncate(time.Second),
	}
	if err := js.Create(ctx, j); err != nil {
		t.Fatalf("create: %v", err)
	}

	got, err := js.Get(ctx, j.ID)
	if err != nil {
		t.Fatalf("get: %v", err)
	}
	if got.ID != j.ID {
		t.Fatalf("want id %q, got %q", j.ID, got.ID)
	}
	if !slices.Equal(got.Command, j.Command) {
		t.Fatalf("want command %v, got %v", j.Command, got.Command)
	}
	if got.Requires.OS != j.Requires.OS {
		t.Fatalf("want requires.os %q, got %q", j.Requires.OS, got.Requires.OS)
	}
	if got.Status != JobQueued {
		t.Fatalf("want status %q, got %q", JobQueued, got.Status)
	}
	if got.PoolID != j.PoolID || got.Submitter != j.Submitter {
		t.Fatalf("ownership after create: got pool=%q submitter=%q, want pool=%q submitter=%q", got.PoolID, got.Submitter, j.PoolID, j.Submitter)
	}
	if !got.CreatedAt.Equal(j.CreatedAt) {
		t.Fatalf("want created_at %v, got %v", j.CreatedAt, got.CreatedAt)
	}

	if err := js.Create(ctx, j); !errors.Is(err, ErrExists) {
		t.Fatalf("want ErrExists for duplicate id, got %v", err)
	}

	j.Status = JobAssigned
	j.PoolID = "pool-b"
	j.Submitter = "bob"
	j.NodeID = "node-a"
	j.ExitCode = 3
	j.Stdout = "hi\n"
	j.Stderr = "boom \u00e9\n"
	started := j.CreatedAt.Add(5 * time.Second)
	finished := j.CreatedAt.Add(95 * time.Second)
	j.StartedAt, j.FinishedAt = &started, &finished
	if err := js.Update(ctx, j); err != nil {
		t.Fatalf("update: %v", err)
	}

	got, err = js.Get(ctx, j.ID)
	if err != nil {
		t.Fatalf("get after update: %v", err)
	}
	if got.Status != JobAssigned {
		t.Fatalf("want status %q, got %q", JobAssigned, got.Status)
	}
	if got.PoolID != j.PoolID || got.Submitter != j.Submitter {
		t.Fatalf("ownership after update: got pool=%q submitter=%q, want pool=%q submitter=%q", got.PoolID, got.Submitter, j.PoolID, j.Submitter)
	}
	if got.NodeID != "node-a" {
		t.Fatalf("want node_id %q, got %q", "node-a", got.NodeID)
	}
	if got.ExitCode != 3 {
		t.Fatalf("want exit_code 3, got %d", got.ExitCode)
	}
	if got.Stdout != "hi\n" {
		t.Fatalf("want stdout %q, got %q", "hi\n", got.Stdout)
	}
	if got.StartedAt == nil || !got.StartedAt.Equal(started) || got.FinishedAt == nil || !got.FinishedAt.Equal(finished) {
		t.Fatalf("want started_at %v finished_at %v, got %v %v", started, finished, got.StartedAt, got.FinishedAt)
	}
	if got.Stderr != "boom \u00e9\n" {
		t.Fatalf("want stderr %q, got %q", "boom \u00e9\n", got.Stderr)
	}

	list, err := js.List(ctx)
	if err != nil {
		t.Fatalf("list: %v", err)
	}
	if len(list) != 1 {
		t.Fatalf("want 1 job, got %d", len(list))
	}
	if list[0].PoolID != j.PoolID || list[0].Submitter != j.Submitter {
		t.Fatalf("ownership in list: got pool=%q submitter=%q", list[0].PoolID, list[0].Submitter)
	}
	if list[0].ID != j.ID {
		t.Fatalf("want id %q, got %q", j.ID, list[0].ID)
	}

	if _, err := js.Get(ctx, "nope"); !errors.Is(err, ErrNotFound) {
		t.Fatalf("want ErrNotFound, got %v", err)
	}

	if err := js.Update(ctx, Job{ID: "nope"}); !errors.Is(err, ErrNotFound) {
		t.Fatalf("want ErrNotFound updating missing job, got %v", err)
	}
}

func testJobFilters(t *testing.T, js JobStore) {
	t.Helper()
	ctx := context.Background()
	base := time.Now().UTC().Truncate(time.Second)

	add := func(id string, status JobStatus, pool string, age int) {
		t.Helper()
		j := Job{
			ID:        id,
			Command:   []string{"true"},
			Status:    status,
			PoolID:    pool,
			Submitter: "alice",
			CreatedAt: base.Add(time.Duration(age) * time.Second),
			Stdout:    "out-" + id,
		}
		if err := js.Create(ctx, j); err != nil {
			t.Fatalf("create %s: %v", id, err)
		}
	}
	add("f-done", JobDone, "pool-a", 0)
	add("f-queued", JobQueued, "pool-a", 1)
	add("f-failed", JobFailed, "pool-b", 2)
	add("f-assigned", JobAssigned, "pool-b", 3)
	add("f-running", JobRunning, "pool-a", 4)

	ids := func(jobs []Job) []string {
		out := make([]string, len(jobs))
		for i, j := range jobs {
			out[i] = j.ID
		}
		return out
	}

	active, err := js.ListActive(ctx)
	if err != nil {
		t.Fatalf("list active: %v", err)
	}
	if want := []string{"f-queued", "f-assigned", "f-running"}; !slices.Equal(ids(active), want) {
		t.Fatalf("ListActive: want %v, got %v", want, ids(active))
	}
	if active[0].Stdout != "out-f-queued" {
		t.Fatalf("ListActive must return complete rows, got stdout %q", active[0].Stdout)
	}

	poolA, err := js.ListPool(ctx, "pool-a")
	if err != nil {
		t.Fatalf("list pool: %v", err)
	}
	if want := []string{"f-done", "f-queued", "f-running"}; !slices.Equal(ids(poolA), want) {
		t.Fatalf("ListPool: want %v, got %v", want, ids(poolA))
	}
	for _, j := range poolA {
		if j.Stdout != "" || j.Stderr != "" {
			t.Fatalf("ListPool must leave output empty, got stdout %q for %s", j.Stdout, j.ID)
		}
	}
	if got, _ := js.ListPool(ctx, "no-such-pool"); len(got) != 0 {
		t.Fatalf("ListPool for an unknown pool: want none, got %v", ids(got))
	}
}

// testJobSameSecondOrder checks that jobs created in the same second list in
// the order they were created, not by ID.
func testJobSameSecondOrder(t *testing.T, js JobStore) {
	t.Helper()
	ctx := context.Background()
	created := time.Now().UTC().Truncate(time.Second)

	for _, id := range []string{"z-first", "a-second"} {
		j := Job{ID: id, Command: []string{"true"}, Status: JobQueued, PoolID: "pool-a", Submitter: "alice", CreatedAt: created}
		if err := js.Create(ctx, j); err != nil {
			t.Fatalf("create %s: %v", id, err)
		}
	}

	list, err := js.ListActive(ctx)
	if err != nil {
		t.Fatalf("list active: %v", err)
	}
	if len(list) != 2 || list[0].ID != "z-first" || list[1].ID != "a-second" {
		t.Fatalf("want [z-first a-second], got %v", list)
	}
}

func TestMemJobs(t *testing.T) {
	testJobRoundTrip(t, NewMemJobs())
	testJobFilters(t, NewMemJobs())
	testJobSameSecondOrder(t, NewMemJobs())
}

func TestSQLiteJobs(t *testing.T) {
	path := filepath.Join(t.TempDir(), "relay.db")

	db, err := NewSQLite(path)
	if err != nil {
		t.Fatalf("new sqlite: %v", err)
	}
	defer db.Close()

	jobs, err := NewSQLiteJobs(db.DB())
	if err != nil {
		t.Fatalf("new sqlite jobs: %v", err)
	}

	testJobRoundTrip(t, jobs)
}

func TestSQLiteJobFilters(t *testing.T) {
	db, err := NewSQLite(filepath.Join(t.TempDir(), "relay.db"))
	if err != nil {
		t.Fatalf("new sqlite: %v", err)
	}
	defer db.Close()

	jobs, err := NewSQLiteJobs(db.DB())
	if err != nil {
		t.Fatalf("new sqlite jobs: %v", err)
	}

	testJobFilters(t, jobs)
}

func TestSQLiteJobSameSecondOrder(t *testing.T) {
	db, err := NewSQLite(filepath.Join(t.TempDir(), "relay.db"))
	if err != nil {
		t.Fatalf("new sqlite: %v", err)
	}
	defer db.Close()

	jobs, err := NewSQLiteJobs(db.DB())
	if err != nil {
		t.Fatalf("new sqlite jobs: %v", err)
	}

	testJobSameSecondOrder(t, jobs)
}
