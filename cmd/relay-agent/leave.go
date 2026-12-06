package main

import (
	"context"
	"errors"
	"flag"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"os"
	"os/signal"
	"syscall"
	"time"

	"github.com/cachebag/relay/internal/agent"
	"github.com/cachebag/relay/internal/store"
)

// runLeave handles `relay-agent leave`: it takes this machine out of its pool
// and deletes the agent's local data. It returns the exit code.
func runLeave(args []string, stdout, stderr io.Writer) int {
	fs := flag.NewFlagSet("leave", flag.ContinueOnError)
	fs.SetOutput(stderr)

	scheduler := fs.String("scheduler", schedulerDefault(), "scheduler base URL")
	poolToken := fs.String("pool-token", poolTokenDefault(), "join token for the pool (or set RELAY_POOL_TOKEN)")
	drainFirst := fs.Bool("drain", false, "let the running agent finish its current job and report it before leaving")

	if err := fs.Parse(args); err != nil {
		return 2
	}

	if *poolToken == "" {
		fmt.Fprintln(stderr, "relay-agent leave: pool token is required, use --pool-token or set RELAY_POOL_TOKEN")
		return 2
	}

	id, err := agent.SavedNodeID()
	if errors.Is(err, agent.ErrNoSavedID) {
		fmt.Fprintln(stderr, "relay-agent leave: this machine has no saved node ID, so it hasn't joined a pool from here or it already left")
		return 1
	}
	if err != nil {
		fmt.Fprintf(stderr, "relay-agent leave: can't read this machine's node ID: %v\n", err)
		return 1
	}

	node, err := agent.Collect()
	if err != nil {
		fmt.Fprintf(stderr, "relay-agent leave: %v\n", err)
		return 1
	}
	node.ID = id

	client := &http.Client{Timeout: 5 * time.Second}
	if *drainFirst {
		interrupts := make(chan os.Signal, 2)
		signal.Notify(interrupts, os.Interrupt, syscall.SIGTERM)
		defer signal.Stop(interrupts)
		o := defaultDrainOpts(client, *scheduler, *poolToken, node.ID)
		return drain(context.Background(), client, *scheduler, *poolToken, node, agent.ClearLocalData, interrupts, o, stdout, stderr)
	}
	return leave(context.Background(), client, *scheduler, *poolToken, node, agent.ClearLocalData, stdout, stderr)
}

// leave removes node from its pool, then clears local data with clear. It is
// separate from runLeave so tests can pass a test server and a fake clear.
func leave(
	ctx context.Context,
	client *http.Client,
	scheduler string,
	token string,
	node store.Node,
	clear func() ([]string, error),
	stdout io.Writer,
	stderr io.Writer) int {

	err := agent.Leave(ctx, client, scheduler, node.ID, token)
	var netErr *url.Error
	switch {
	case errors.Is(err, agent.ErrUnknownNode):
		fmt.Fprintf(stderr, "relay-agent leave: the scheduler has no node %s, so this machine isn't in that pool\n", node.ID)
		fmt.Fprintln(stderr, "nothing was changed")
		return 1
	case errors.Is(err, agent.ErrNotInPool):
		fmt.Fprintln(stderr, "relay-agent leave: the pool token doesn't match this machine's pool")
		return 1
	case errors.As(err, &netErr):
		fmt.Fprintf(stderr, "relay-agent leave: can't reach the scheduler at %s\n", scheduler)
		fmt.Fprintln(stderr, "nothing was changed, try again once the scheduler is reachable")
		return 1
	case err != nil:
		fmt.Fprintf(stderr, "relay-agent leave: %v\n", err)
		return 1
	}

	fmt.Fprintf(stdout, "%s left the pool\n", node.Hostname)

	// A result still waiting to be reported belongs to a job that has just
	// gone back in the queue, so there is nothing worth keeping.
	removed, err := clear()
	for _, path := range removed {
		fmt.Fprintf(stdout, "removed %s\n", path)
	}
	if err != nil {
		fmt.Fprintf(stderr, "relay-agent leave: couldn't remove the agent's local data: %v\n", err)
		return 1
	}

	fmt.Fprintln(stdout, "if relay-agent is still running on this machine, stop it or it will join the pool again")
	return 0
}
