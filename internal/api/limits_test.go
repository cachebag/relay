package api

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"reflect"
	"strings"
	"testing"

	"github.com/cachebag/relay/internal/store"
)

// newLimitsHandler is a handler with a bundles folder and the test pool,
// with any extra options, such as a different file limit.
func newLimitsHandler(t *testing.T, opts ...Option) (http.Handler, store.JobStore) {
	t.Helper()
	pools := store.NewMemPools()
	createTestPool(t, pools)
	jobs := store.NewMemJobs()
	bundles, err := store.NewBundles(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	opts = append([]Option{WithBundles(bundles)}, opts...)
	return NewHandler(store.NewMem(), pools, jobs, store.NewMemCredits(), testServer(), opts...), jobs
}

// postJob sends body as a plain JSON job with the test pool's token.
func postJob(h http.Handler, body string) *httptest.ResponseRecorder {
	req := httptest.NewRequest(http.MethodPost, "/jobs", strings.NewReader(body))
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("Authorization", "Bearer test-token")
	rec := httptest.NewRecorder()
	h.ServeHTTP(rec, req)
	return rec
}

// limitsOf reads GET /limits.
func limitsOf(t *testing.T, h http.Handler) int64 {
	t.Helper()
	rec := httptest.NewRecorder()
	h.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/limits", nil))
	if rec.Code != http.StatusOK {
		t.Fatalf("GET /limits = %d %s", rec.Code, rec.Body)
	}
	var got struct {
		MaxBundleBytes int64 `json:"max_bundle_bytes"`
	}
	if err := json.NewDecoder(rec.Body).Decode(&got); err != nil {
		t.Fatal(err)
	}
	return got.MaxBundleBytes
}

// GET /limits says 50 MB by default and the scheduler owner's pick otherwise.
func TestLimitsEndpoint(t *testing.T) {
	h, _ := newLimitsHandler(t)
	if got := limitsOf(t, h); got != MaxBundleBytes {
		t.Errorf("default limit = %d, want %d", got, MaxBundleBytes)
	}
	h, _ = newLimitsHandler(t, WithMaxBundleBytes(200<<20))
	if got := limitsOf(t, h); got != 200<<20 {
		t.Errorf("custom limit = %d, want %d", got, 200<<20)
	}
}

// A bundle over the scheduler owner's smaller limit gets 413 naming that
// limit, and one under it is accepted.
func TestCustomBundleLimit(t *testing.T) {
	h, _ := newLimitsHandler(t, WithMaxBundleBytes(1<<20))
	body := map[string]any{"submitter": "alice"}

	small := tgz(t, map[string]string{"run.sh": "echo hi"})
	if rec := postMultipart(h, "/jobs", "test-token", "job", body, "bundle", small); rec.Code != http.StatusCreated {
		t.Fatalf("small bundle = %d %s", rec.Code, rec.Body)
	}

	big := make([]byte, 2<<20)
	rec := postMultipart(h, "/jobs", "test-token", "job", body, "bundle", big)
	if rec.Code != http.StatusRequestEntityTooLarge {
		t.Fatalf("big bundle = %d %s, want 413", rec.Code, rec.Body)
	}
	if !strings.Contains(rec.Body.String(), "files must be 1 MB or less") {
		t.Errorf("413 body = %q, want the 1 MB limit in it", rec.Body)
	}
}

// Resource ranges and the job's output limit are stored on the job, and a
// job with no output limit gets the scheduler's.
func TestJobCreateStoresResourceRanges(t *testing.T) {
	h, jobs := newLimitsHandler(t)
	rec := postJob(h, `{"command":["echo"],"submitter":"alice","requires":{
		"min_cpus":4,"max_cpus":8,"min_mem_bytes":8589934592,"min_disk_bytes":1073741824,
		"max_output_bytes":10485760}}`)
	if rec.Code != http.StatusCreated {
		t.Fatalf("POST /jobs = %d %s", rec.Code, rec.Body)
	}
	var created struct{ ID string }
	json.NewDecoder(rec.Body).Decode(&created)
	j, err := jobs.Get(context.Background(), created.ID)
	if err != nil {
		t.Fatal(err)
	}
	want := store.Requires{MinCPUs: 4, MaxCPUs: 8, MinMemBytes: 8 << 30, MinDiskBytes: 1 << 30, MaxOutputBytes: 10 << 20}
	if !reflect.DeepEqual(j.Requires, want) {
		t.Errorf("requires = %+v, want %+v", j.Requires, want)
	}

	rec = postJob(h, `{"command":["echo"],"submitter":"alice"}`)
	json.NewDecoder(rec.Body).Decode(&created)
	j, _ = jobs.Get(context.Background(), created.ID)
	if j.Requires.MaxOutputBytes != MaxBundleBytes {
		t.Errorf("default max_output_bytes = %d, want %d", j.Requires.MaxOutputBytes, MaxBundleBytes)
	}
}

// Ranges that make no sense, and an output limit over the scheduler's, are 400.
func TestJobCreateRejectsBadRanges(t *testing.T) {
	h, _ := newLimitsHandler(t)
	for name, requires := range map[string]string{
		"min over max":      `{"min_cpus":8,"max_cpus":4}`,
		"negative mem":      `{"min_mem_bytes":-1}`,
		"negative output":   `{"max_output_bytes":-5}`,
		"output over limit": `{"max_output_bytes":209715200}`,
	} {
		rec := postJob(h, `{"command":["echo"],"submitter":"alice","requires":`+requires+`}`)
		if rec.Code != http.StatusBadRequest {
			t.Errorf("%s: got %d %s, want 400", name, rec.Code, rec.Body)
		}
	}
}
