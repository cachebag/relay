package agent

import (
	"context"
	"os/exec"
	"runtime"
	"strings"
	"time"
)

// detectGPU names this machine's graphics cards, comma separated, or "" when
// it finds none. It only knows NVIDIA cards, through nvidia-smi, and Apple
// silicon, where the chip is the GPU.
func detectGPU() string {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()

	if out, err := exec.CommandContext(ctx, "nvidia-smi", "--query-gpu=name", "--format=csv,noheader").Output(); err == nil {
		if names := gpuNames(string(out)); names != "" {
			return names
		}
	}
	if runtime.GOOS == "darwin" && runtime.GOARCH == "arm64" {
		if out, err := exec.CommandContext(ctx, "sysctl", "-n", "machdep.cpu.brand_string").Output(); err == nil {
			return gpuNames(string(out))
		}
	}
	return ""
}

// gpuNames joins one name per line into the comma separated list a node
// reports.
func gpuNames(out string) string {
	var names []string
	for _, line := range strings.Split(out, "\n") {
		if name := strings.TrimSpace(line); name != "" {
			names = append(names, name)
		}
	}
	return strings.Join(names, ", ")
}
