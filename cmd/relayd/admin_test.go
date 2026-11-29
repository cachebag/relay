package main

import (
	"bytes"
	"context"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"testing"

	"github.com/cachebag/relay/internal/store"
)

// TestEnsureAdminToken checks #96: the first start makes and prints a token,
// a second start doesn't, and --new-admin-token replaces it so the old one
// stops matching.
func TestEnsureAdminToken(t *testing.T) {
	ctx := context.Background()
	srv := store.NewMemServer()
	tokenPath := filepath.Join(t.TempDir(), adminTokenFileName)

	var out bytes.Buffer
	created, err := ensureAdminToken(ctx, srv, &out, false, tokenPath)
	if err != nil {
		t.Fatal(err)
	}
	if !created {
		t.Fatal("first start should make a token")
	}
	first := tokenFrom(t, out.String())
	hash, _ := srv.AdminTokenHash(ctx)
	if hash != store.HashToken(first) {
		t.Error("stored hash does not match the printed token")
	}
	if !strings.Contains(out.String(), "shown only once") {
		t.Errorf("expected a warning, got:\n%s", out.String())
	}

	out.Reset()
	created, err = ensureAdminToken(ctx, srv, &out, false, tokenPath)
	if err != nil {
		t.Fatal(err)
	}
	if created || out.Len() != 0 {
		t.Errorf("second start should keep the token and print nothing, got created=%v output=%q", created, out.String())
	}

	out.Reset()
	created, err = ensureAdminToken(ctx, srv, &out, true, tokenPath)
	if err != nil {
		t.Fatal(err)
	}
	if !created {
		t.Fatal("--new-admin-token should make a token")
	}
	second := tokenFrom(t, out.String())
	hash, _ = srv.AdminTokenHash(ctx)
	if second == first || hash == store.HashToken(first) {
		t.Error("old token still matches after replacement")
	}
	if hash != store.HashToken(second) {
		t.Error("stored hash does not match the new token")
	}
}

// TestAdminTokenPath checks that the token file sits beside the database it
// belongs to.
func TestAdminTokenPath(t *testing.T) {
	if got := adminTokenPath("relay.db"); got != adminTokenFileName {
		t.Errorf("relay.db in the working directory: got %q, want %q", got, adminTokenFileName)
	}
	want := filepath.Join(filepath.FromSlash("/home/admin/.config/relay"), adminTokenFileName)
	if got := adminTokenPath(filepath.Join(filepath.Dir(want), "relay.db")); got != want {
		t.Errorf("got %q, want %q", got, want)
	}
}

// TestEnsureAdminTokenWritesTokenFile checks that the token relayd prints
// once is kept in an owner-only file beside relay.db, so the CLI can find it
// again after a stop/start cycle instead of telling the admin it doesnt exist.
func TestEnsureAdminTokenWritesTokenFile(t *testing.T) {
	ctx := context.Background()
	srv := store.NewMemServer()
	db := filepath.Join(t.TempDir(), "relay.db")
	tokenPath := adminTokenPath(db)

	var out bytes.Buffer
	if _, err := ensureAdminToken(ctx, srv, &out, false, tokenPath); err != nil {
		t.Fatal(err)
	}
	token := tokenFrom(t, out.String())

	saved, err := os.ReadFile(tokenPath)
	if err != nil {
		t.Fatal(err)
	}
	if strings.TrimSpace(string(saved)) != token {
		t.Errorf("token file holds %q, want the printed token %q", strings.TrimSpace(string(saved)), token)
	}
	if runtime.GOOS != "windows" {
		info, err := os.Stat(tokenPath)
		if err != nil {
			t.Fatal(err)
		}
		if info.Mode().Perm() != 0o600 {
			t.Errorf("token file mode is %v, want -rw-------", info.Mode().Perm())
		}
	}

	out.Reset()
	created, err := ensureAdminToken(ctx, srv, &out, false, tokenPath)
	if err != nil {
		t.Fatal(err)
	}
	if created || out.Len() != 0 {
		t.Errorf("second start should print nothing, got created=%v output=%q", created, out.String())
	}
	if again, err := os.ReadFile(tokenPath); err != nil || strings.TrimSpace(string(again)) != token {
		t.Errorf("second start changed the token file: %q err=%v", strings.TrimSpace(string(again)), err)
	}
}

// TestEnsureAdminTokenNewTokenReplacesTokenFile checks that recovering a lost
// token rewrites the file, so the CLI stops offering the dead token.
func TestEnsureAdminTokenNewTokenReplacesTokenFile(t *testing.T) {
	ctx := context.Background()
	srv := store.NewMemServer()
	tokenPath := adminTokenPath(filepath.Join(t.TempDir(), "relay.db"))

	var out bytes.Buffer
	if _, err := ensureAdminToken(ctx, srv, &out, false, tokenPath); err != nil {
		t.Fatal(err)
	}
	old := tokenFrom(t, out.String())

	out.Reset()
	if _, err := ensureAdminToken(ctx, srv, &out, true, tokenPath); err != nil {
		t.Fatal(err)
	}
	newToken := tokenFrom(t, out.String())

	saved, err := os.ReadFile(tokenPath)
	if err != nil {
		t.Fatal(err)
	}
	if got := strings.TrimSpace(string(saved)); got != newToken {
		t.Errorf("token file holds %q, want the new token %q", got, newToken)
	}
	if got := strings.TrimSpace(string(saved)); got == old {
		t.Error("the replaced token is still in the token file")
	}
	hash, _ := srv.AdminTokenHash(ctx)
	if store.HashToken(strings.TrimSpace(string(saved))) != hash {
		t.Error("token file no longer matches the hash relay.db holds")
	}
}

// TestEnsureAdminTokenLegacyWritesNoTokenFile verifies that a database made
// before the token file existed does not write a new token file.
func TestEnsureAdminTokenLegacyWritesNoTokenFile(t *testing.T) {
	ctx := context.Background()
	srv := store.NewMemServer()
	if err := srv.SetAdminTokenHash(ctx, store.HashToken("legacy-token")); err != nil {
		t.Fatal(err)
	}
	tokenPath := adminTokenPath(filepath.Join(t.TempDir(), "relay.db"))

	var out bytes.Buffer
	created, err := ensureAdminToken(ctx, srv, &out, false, tokenPath)
	if err != nil {
		t.Fatal(err)
	}
	if created || out.Len() != 0 {
		t.Errorf("legacy database should stay quiet, got created=%v output=%q", created, out.String())
	}
	if _, err := os.Stat(tokenPath); !os.IsNotExist(err) {
		t.Errorf("no token was made, so no token file should appear: %v", err)
	}
}

// TestEnsureAdminTokenUnwritableTokenFile verifies that a token file the
// scheduler cannot write to wont cause the scheduler to stop running,
// communicates that the scheduler cannot write the file, and keeps the
// token the first line of output so the admin can still copy it.
func TestEnsureAdminTokenUnwritableTokenFile(t *testing.T) {
	ctx := context.Background()
	srv := store.NewMemServer()
	tokenPath := adminTokenPath(filepath.Join(t.TempDir(), "gone", "relay.db"))

	var out bytes.Buffer
	created, err := ensureAdminToken(ctx, srv, &out, false, tokenPath)
	if err != nil {
		t.Fatal(err)
	}
	if !created {
		t.Fatal("a token file that cannot be written should not stop the first start")
	}
	token := tokenFrom(t, out.String())
	hash, _ := srv.AdminTokenHash(ctx)
	if hash != store.HashToken(token) {
		t.Error("token was not stored even though the file failed")
	}
	message := out.String()
	if !strings.Contains(message, "could not save the server admin token") ||
		!strings.Contains(message, tokenPath) {
		t.Errorf("expected a warning naming %s, got:\n%s", tokenPath, message)
	}
	if count := strings.Count(message, token); count != 1 {
		t.Errorf("the token should appear once, appeared %d times in:\n%s", count, message)
	}
}

// TestWriteAdminToken verifies the file is replaced whole and that no path means
// there is simply nowhere to save it.
func TestWriteAdminToken(t *testing.T) {
	path := adminTokenPath(filepath.Join(t.TempDir(), "relay.db"))
	if err := writeAdminToken(path, "first"); err != nil {
		t.Fatal(err)
	}
	if err := writeAdminToken(path, "second"); err != nil {
		t.Fatal(err)
	}
	saved, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	if string(saved) != "second\n" {
		t.Errorf("got %q, want the new token on one line", string(saved))
	}
	leftovers, err := filepath.Glob(filepath.Join(filepath.Dir(path), adminTokenFileName+".*"))
	if err != nil {
		t.Fatal(err)
	}
	if len(leftovers) != 0 {
		t.Errorf("temporary files left behind: %v", leftovers)
	}
	if err := writeAdminToken("", "third"); err != nil {
		t.Errorf("no path should not be an error, got %v", err)
	}
}

// tokenFrom pulls the token out of ensureAdminToken's first output line.
func tokenFrom(t *testing.T, out string) string {
	t.Helper()
	line, _, _ := strings.Cut(out, "\n")
	_, token, ok := strings.Cut(line, "server admin token: ")
	if !ok || len(token) != 32 {
		t.Fatalf("expected a 32-character token line, got %q", line)
	}
	return token
}
