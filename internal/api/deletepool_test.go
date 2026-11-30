package api

import (
	"context"
	"errors"
	"net/http"
	"net/http/httptest"
	"testing"

	"github.com/cachebag/relay/internal/store"
)

// deletePool sends DELETE /pools/{id} with the given bearer token ("" for
// none) and returns the status code.
func deletePool(handler http.Handler, id, token string) int {
	req := httptest.NewRequest(http.MethodDelete, "/pools/"+id, nil)
	if token != "" {
		req.Header.Set("Authorization", "Bearer "+token)
	}
	rec := httptest.NewRecorder()
	handler.ServeHTTP(rec, req)
	return rec.Code
}

// newDeletePoolHandler is newRemoveHandler plus an empty pool p3 whose
// admin token is "admin3".
func newDeletePoolHandler(t *testing.T, js ...store.Job) (http.Handler, *store.MemPools) {
	t.Helper()
	ctx := context.Background()
	handler, _, _, pools := newRemoveHandler(t, js...)
	if err := pools.Create(ctx, store.Pool{ID: "p3", Name: "three", Token: "tok3"}); err != nil {
		t.Fatalf("failed to create pool: %v", err)
	}
	if err := pools.SetAdminTokenHash(ctx, "p3", store.HashToken("admin3")); err != nil {
		t.Fatalf("failed to set admin token: %v", err)
	}
	return handler, pools
}

func TestDeleteEmptyPool(t *testing.T) {
	handler, pools := newDeletePoolHandler(t, store.Job{ID: "j1", PoolID: "p3", Status: store.JobDone})

	if code := deletePool(handler, "p3", testServerToken); code != http.StatusNoContent {
		t.Fatalf("want 204, got %d", code)
	}
	if _, err := pools.Get(context.Background(), "p3"); !errors.Is(err, store.ErrNotFound) {
		t.Fatalf("want pool gone, got %v", err)
	}
	if code := deletePool(handler, "p3", testServerToken); code != http.StatusNotFound {
		t.Fatalf("want 404 deleting again, got %d", code)
	}
}

func TestDeletePoolRefusesNonEmpty(t *testing.T) {
	for _, status := range []store.JobStatus{store.JobQueued, store.JobAssigned, store.JobRunning} {
		handler, _ := newDeletePoolHandler(t, store.Job{ID: "j1", PoolID: "p3", Status: status})
		if code := deletePool(handler, "p3", testServerToken); code != http.StatusConflict {
			t.Errorf("%s job: want 409, got %d", status, code)
		}
	}

	handler, pools := newDeletePoolHandler(t)
	if code := deletePool(handler, "p1", testServerToken); code != http.StatusConflict {
		t.Fatalf("pool with a node: want 409, got %d", code)
	}
	if _, err := pools.Get(context.Background(), "p1"); err != nil {
		t.Fatalf("refused pool should still exist: %v", err)
	}
}

func TestDeletePoolRejected(t *testing.T) {
	handler, pools := newDeletePoolHandler(t)

	cases := []struct {
		name  string
		id    string
		token string
		want  int
	}{
		{"missing token", "p3", "", http.StatusUnauthorized},
		{"wrong token", "p3", "nope", http.StatusUnauthorized},
		{"pool admin token", "p3", "admin3", http.StatusUnauthorized},
		{"join token", "p3", "tok3", http.StatusUnauthorized},
		{"unknown pool", "nope", testServerToken, http.StatusNotFound},
	}
	for _, c := range cases {
		if code := deletePool(handler, c.id, c.token); code != c.want {
			t.Errorf("%s: want %d, got %d", c.name, c.want, code)
		}
	}

	if _, err := pools.Get(context.Background(), "p3"); err != nil {
		t.Fatalf("rejected requests should leave the pool: %v", err)
	}
}
