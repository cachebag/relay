package agent

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io/fs"
	"log"
	"net/http"
	"os"
	"path/filepath"
	"strings"
)

type DrainMode int

const (
	DrainNone DrainMode = iota
	DrainFinish
	DrainNow
	DrainStop
)

var ErrLeft = errors.New("left the pool")

const LeftExitMsg = "relay-agent: left the pool"

var ErrDrainStopped = errors.New("stopped after finishing its job")

const DrainStoppedExitMsg = "relay-agent: stopped after finishing its job"

func drainPath(dir, token string) string {
	sum := sha256.Sum256([]byte(token))
	return filepath.Join(dir, "drain-"+hex.EncodeToString(sum[:8]))
}

func RequestDrain(token string, mode DrainMode) error {
	return requestDrain(defaultCacheDir(), token, mode)
}

func requestDrain(dir, token string, mode DrainMode) error {
	if dir == "" {
		return errors.New("no cache directory to leave a drain request in")
	}
	word := "finish"
	switch mode {
	case DrainNow:
		word = "now"
	case DrainStop:
		word = "stop"
	}
	if err := os.MkdirAll(dir, 0o700); err != nil {
		return err
	}
	path := drainPath(dir, token)
	if err := os.WriteFile(path+".tmp", []byte(word), 0o600); err != nil {
		return err
	}
	return os.Rename(path+".tmp", path)
}

func readDrain(dir, token string) DrainMode {
	if dir == "" {
		return DrainNone
	}
	data, err := os.ReadFile(drainPath(dir, token))
	if err != nil {
		return DrainNone
	}
	switch strings.TrimSpace(string(data)) {
	case "now":
		return DrainNow
	case "stop":
		return DrainStop
	}
	return DrainFinish
}

func DrainState(token string) (acked, waiting bool) {
	return drainState(defaultCacheDir(), token)
}

func drainState(dir, token string) (acked, waiting bool) {
	path := drainPath(dir, token)
	_, err := os.Stat(path)
	waiting = err == nil
	_, err = os.Stat(path + ".ack")
	acked = err == nil
	return acked, waiting
}

func CancelDrain(token string) {
	clearDrain(defaultCacheDir(), token)
}

func clearDrain(dir, token string) {
	if dir == "" {
		return
	}
	path := drainPath(dir, token)
	for _, p := range []string{path, path + ".ack", path + ".tmp"} {
		if err := os.Remove(p); err != nil && !errors.Is(err, fs.ErrNotExist) {
			log.Printf("can't remove %s: %v", p, err)
		}
	}
}

func (a *Agent) readyToLeave() bool {
	switch readDrain(a.identityDir, a.poolToken) {
	case DrainNow:
		return true
	case DrainFinish, DrainStop:
		return !a.busy.Load()
	}
	return false
}

func (a *Agent) drainTick(ctx context.Context, mode DrainMode) bool {
	if !a.draining {
		a.draining = true
		if err := os.WriteFile(drainPath(a.identityDir, a.poolToken)+".ack", nil, 0o600); err != nil {
			log.Printf("can't acknowledge the drain request: %v", err)
		}
		if a.busy.Load() && mode == DrainFinish {
			log.Printf("draining: finishing the running job, then leaving the pool")
		}
		if a.busy.Load() && mode == DrainStop {
			log.Printf("draining: finishing the running job, then stopping")
		}
	}

	finishing := mode == DrainFinish || mode == DrainStop
	if finishing && a.busy.Load() {
		return false
	}
	if finishing && !a.flushPending(ctx) {
		return false
	}
	if mode == DrainStop {
		clearDrain(a.identityDir, a.poolToken)
		a.drainStopped = true
		return true
	}
	if mode == DrainNow && a.busy.Load() {
		log.Printf("leaving now; the running job goes back in the queue")
	}

	err := Leave(ctx, a.client, a.schedulerURL, a.node.ID, a.poolToken)
	if err != nil && !errors.Is(err, ErrUnknownNode) {
		log.Printf("can't leave the pool yet (%v), trying again", err)
		return false
	}
	clearDrain(a.identityDir, a.poolToken)
	a.left = true
	return true
}

func NodeOnline(ctx context.Context, client *http.Client, schedulerURL, nodeID, token string) (bool, error) {
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, strings.TrimRight(schedulerURL, "/")+"/nodes", nil)
	if err != nil {
		return false, err
	}
	req.Header.Set("Authorization", "Bearer "+token)
	resp, err := client.Do(req)
	if err != nil {
		return false, err
	}
	defer resp.Body.Close()

	switch resp.StatusCode {
	case http.StatusOK:
	case http.StatusUnauthorized, http.StatusForbidden:
		return false, ErrNotInPool
	default:
		return false, fmt.Errorf("scheduler returned %d", resp.StatusCode)
	}
	var nodes []struct {
		ID     string `json:"id"`
		Status string `json:"status"`
	}
	if err := json.NewDecoder(resp.Body).Decode(&nodes); err != nil {
		return false, err
	}
	for _, n := range nodes {
		if n.ID == nodeID {
			return n.Status == "online", nil
		}
	}
	return false, ErrUnknownNode
}
