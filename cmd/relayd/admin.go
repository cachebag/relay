package main

import (
	"context"
	"fmt"
	"io"
	"os"
	"path/filepath"

	"github.com/cachebag/relay/internal/store"
)

const adminTokenFileName = "admin-token"

func adminTokenPath(dbPath string) string {
	return filepath.Join(filepath.Dir(dbPath), adminTokenFileName)
}

// ensureAdminToken makes sure relayd has a server admin token.
// On a fresh relay.db it makes one, stores only its hash, prints it
// once with a warning, and keeps a copy beside the database.
func ensureAdminToken(
	ctx context.Context,
	srv store.ServerStore,
	out io.Writer,
	force bool,
	tokenPath string,
) (bool, error) {
	hash, err := srv.AdminTokenHash(ctx)
	if err != nil {
		return false, err
	}
	if hash != "" && !force {
		return false, nil
	}

	token := store.NewToken()
	if err := srv.SetAdminTokenHash(ctx, store.HashToken(token)); err != nil {
		return false, err
	}

	fmt.Fprintf(out, "server admin token: %s\n", token)
	fmt.Fprintln(out, "warning: the server admin token is shown only once. Save it now.")
	fmt.Fprintln(out, "it is needed to create pools: relay pool create <name> --admin-token <token>")
	fmt.Fprintln(out, "lost it? run: relayd --new-admin-token")

	if err := writeAdminToken(tokenPath, token); err != nil {
		fmt.Fprintln(out, "warning:", err)
	}
	return true, nil
}

// writeAdminToken saves token to `path` readable only by its owner,
// replacing the previous token.
func writeAdminToken(path, token string) error {
	if path == "" {
		return nil
	}
	tmp, err := os.CreateTemp(filepath.Dir(path), adminTokenFileName+".*")
	if err != nil {
		return fmt.Errorf(
			"could not save the server admin token to %s: %v; copy the token above",
			path,
			err,
		)
	}
	name := tmp.Name()
	defer os.Remove(name)

	if _, err := tmp.WriteString(token + "\n"); err != nil {
		tmp.Close()
		return fmt.Errorf(
			"could not save the server admin token to %s: %v; copy the token above",
			path,
			err,
		)
	}
	if err := tmp.Chmod(0o600); err != nil {
		tmp.Close()
		return fmt.Errorf(
			"could not make the server admin token file %s private: %v",
			path,
			err,
		)
	}
	if err := tmp.Sync(); err != nil {
		tmp.Close()
		return fmt.Errorf(
			"could not save the server admin token to %s: %v; copy the token above",
			path,
			err,
		)
	}
	if err := tmp.Close(); err != nil {
		return fmt.Errorf(
			"could not save the server admin token to %s: %v; copy the token above",
			path,
			err,
		)
	}
	if err := os.Rename(name, path); err != nil {
		return fmt.Errorf(
			"could not save the server admin token to %s: %v; copy the token above",
			path,
			err,
		)
	}
	return nil
}
