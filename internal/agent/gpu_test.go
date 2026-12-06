package agent

import "testing"

func TestGPUNames(t *testing.T) {
	for in, want := range map[string]string{
		"":                          "",
		"\n":                        "",
		"NVIDIA GeForce RTX 3060\n": "NVIDIA GeForce RTX 3060",
		"Tesla T4\r\nTesla T4\r\n":  "Tesla T4, Tesla T4",
		"  Apple M2 Pro  \n":        "Apple M2 Pro",
	} {
		if got := gpuNames(in); got != want {
			t.Errorf("gpuNames(%q) = %q, want %q", in, got, want)
		}
	}
}
