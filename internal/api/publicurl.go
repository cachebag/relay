package api

import "github.com/cachebag/relay/internal/store"

type Option func(*handlerConfig)

type handlerConfig struct {
	publicURL func() string
	// bundles is where job files are kept. Nil means this scheduler
	// doesn't take them, and uploads get 503.
	bundles *store.Bundles
	// db is the scheduler's SQLite database. Nil means this handler
	// cannot serve /admin/backup.
	db *store.SQLite
	// maxBundle caps job files in and out/ coming back, as gzipped tars.
	// The scheduler owner picks it; 0 means MaxBundleBytes.
	maxBundle int64
}

// WithMaxBundleBytes sets the most a job's files and its out/ may be, as
// gzipped tars. 0 or less keeps the default MaxBundleBytes.
func WithMaxBundleBytes(n int64) Option {
	return func(c *handlerConfig) {
		c.maxBundle = n
	}
}

// WithBundles turns on job files, stored in b.
func WithBundles(b *store.Bundles) Option {
	return func(c *handlerConfig) {
		c.bundles = b
	}
}

func WithPublicURL(get func() string) Option {
	return func(c *handlerConfig) {
		c.publicURL = get
	}
}

// WithDatabase enables the database backup endpoint.
func WithDatabase(db *store.SQLite) Option {
	return func(c *handlerConfig) {
		c.db = db
	}
}

func newHandlerConfig(opts []Option) handlerConfig {
	c := handlerConfig{}
	for _, opt := range opts {
		opt(&c)
	}
	if c.publicURL == nil {
		c.publicURL = func() string { return "" }
	}
	if c.maxBundle <= 0 {
		c.maxBundle = MaxBundleBytes
	}
	return c
}
