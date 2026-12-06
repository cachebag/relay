package main

import (
	"context"
	"fmt"
	"io"
	"net/http"
	"os"
	"time"

	"github.com/cachebag/relay/internal/agent"
	"github.com/cachebag/relay/internal/store"
)

type drainOpts struct {
	poll        time.Duration
	ackWait     time.Duration
	nowWait     time.Duration
	onlineEvery time.Duration

	request func(agent.DrainMode) error
	state   func() (acked, waiting bool)
	cancel  func()
	online  func(ctx context.Context) (bool, error)
}

func defaultDrainOpts(client *http.Client, schedulerURL, token, nodeID string) drainOpts {
	return drainOpts{
		poll:        500 * time.Millisecond,
		ackWait:     25 * time.Second,
		nowWait:     15 * time.Second,
		onlineEvery: 10 * time.Second,
		request:     func(m agent.DrainMode) error { return agent.RequestDrain(token, m) },
		state:       func() (bool, bool) { return agent.DrainState(token) },
		cancel:      func() { agent.CancelDrain(token) },
		online: func(ctx context.Context) (bool, error) {
			return agent.NodeOnline(ctx, client, schedulerURL, nodeID, token)
		},
	}
}

func drain(
	ctx context.Context,
	client *http.Client,
	scheduler string,
	token string,
	node store.Node,
	clear func() ([]string, error),
	interrupts <-chan os.Signal,
	o drainOpts,
	stdout io.Writer,
	stderr io.Writer) int {

	leaveNow := func() int {
		return leave(ctx, client, scheduler, token, node, clear, stdout, stderr)
	}

	online, err := o.online(ctx)
	if err != nil {
		return leaveNow()
	}
	if !online {
		fmt.Fprintf(stdout, "no relay-agent is running for this pool on %s, so there's no job to finish; leaving now\n", node.Hostname)
		return leaveNow()
	}
	if err := o.request(agent.DrainFinish); err != nil {
		fmt.Fprintf(stderr, "relay-agent leave: can't ask the agent to drain (%v); leaving now\n", err)
		return leaveNow()
	}
	fmt.Fprintf(stdout, "draining: %s finishes its running job, then leaves the pool\n", node.Hostname)
	fmt.Fprintln(stdout, "press Ctrl+C twice to leave now and put the job back in the queue")

	start := time.Now()
	lastOnline := start
	var nowSince time.Time
	presses := 0
	tick := time.NewTicker(o.poll)
	defer tick.Stop()

	for {
		select {
		case <-interrupts:
			presses++
			switch presses {
			case 1:
				fmt.Fprintln(stdout, "still draining; press Ctrl+C again to leave now (the job goes back in the queue)")
				continue
			case 2:
				if err := o.request(agent.DrainNow); err != nil {
					o.cancel()
					fmt.Fprintf(stderr, "relay-agent leave: can't tell the agent to leave now (%v); leaving from here\n", err)
					return leaveNow()
				}
				fmt.Fprintln(stdout, "leaving now; the job goes back in the queue")
				nowSince = time.Now()
			}
		case <-tick.C:
		}

		acked, waiting := o.state()
		if !waiting {
			fmt.Fprintf(stdout, "%s left the pool\n", node.Hostname)
			return clearAfterDrain(clear, stdout, stderr)
		}
		if !acked && time.Since(start) > o.ackWait {
			o.cancel()
			fmt.Fprintln(stderr, "relay-agent leave: the running relay-agent didn't answer the drain request (it may be older than --drain); leaving now instead")
			return leaveNow()
		}
		if !nowSince.IsZero() && time.Since(nowSince) > o.nowWait {
			o.cancel()
			fmt.Fprintln(stderr, "relay-agent leave: the agent didn't leave in time; leaving from here")
			return leaveNow()
		}
		if time.Since(lastOnline) > o.onlineEvery {
			lastOnline = time.Now()
			if on, err := o.online(ctx); err == nil && !on {
				o.cancel()
				fmt.Fprintln(stderr, "relay-agent leave: the agent stopped before it finished; leaving now")
				return leaveNow()
			}
		}
	}
}

func clearAfterDrain(clear func() ([]string, error), stdout, stderr io.Writer) int {
	removed, err := clear()
	for _, path := range removed {
		fmt.Fprintf(stdout, "removed %s\n", path)
	}
	if err != nil {
		fmt.Fprintf(stderr, "relay-agent leave: couldn't remove the agent's local data: %v\n", err)
		return 1
	}
	return 0
}
