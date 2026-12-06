package agent

import (
	"os"
	"path/filepath"

	"github.com/shirou/gopsutil/v4/disk"
)

// freeDisk is the free space, in bytes, on the drive that holds path. The
// jobs folder may not exist yet, so it walks up to the nearest folder that
// does. 0 when nothing can be measured, which the scheduler treats as
// "unknown" and only matters for jobs that ask for disk space.
func freeDisk(path string) int64 {
	for {
		if _, err := os.Stat(path); err == nil {
			break
		}
		parent := filepath.Dir(path)
		if parent == path {
			return 0
		}
		path = parent
	}
	u, err := disk.Usage(path)
	if err != nil {
		return 0
	}
	return int64(u.Free)
}
