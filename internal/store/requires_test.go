package store

import "testing"

// CheckRanges accepts open-ended and sensible ranges and refuses negative
// numbers or a minimum over its maximum.
func TestRequiresCheckRanges(t *testing.T) {
	for _, c := range []struct {
		name string
		r    Requires
		ok   bool
	}{
		{"empty", Requires{}, true},
		{"min only", Requires{MinCPUs: 4}, true},
		{"max only", Requires{MaxMemBytes: 8 << 30}, true},
		{"min equals max", Requires{MinDiskBytes: 10, MaxDiskBytes: 10}, true},
		{"min over max", Requires{MinCPUs: 8, MaxCPUs: 4}, false},
		{"negative min", Requires{MinMemBytes: -1}, false},
		{"negative max", Requires{MaxDiskBytes: -1}, false},
		{"negative output", Requires{MaxOutputBytes: -1}, false},
	} {
		if err := c.r.CheckRanges(); (err == nil) != c.ok {
			t.Errorf("%s: CheckRanges() = %v, want ok=%v", c.name, err, c.ok)
		}
	}
}

// WantsResources is true only when a minimum was asked for.
func TestRequiresWantsResources(t *testing.T) {
	if (Requires{OS: "linux", MaxCPUs: 4}).WantsResources() {
		t.Error("an OS and a max alone want resources")
	}
	if !(Requires{MinDiskBytes: 1}).WantsResources() {
		t.Error("a disk minimum doesn't want resources")
	}
}
