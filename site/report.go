package main

// review is a compatibility report's review.yml: written by hand, it picks,
// links and describes buckets, and it can't set a number. A published
// snapshot's review.yml holds WithheldCount in place of Withheld.
type review struct {
	Name          string                `yaml:"name"`
	Version       string                `yaml:"version"`
	ReportID      string                `yaml:"report_id"`
	Status        string                `yaml:"status"`
	Tested        string                `yaml:"tested"`
	Teaser        []string              `yaml:"teaser,omitempty"`
	Buckets       map[string]bucketNote `yaml:"buckets,omitempty"`
	Corrections   []string              `yaml:"corrections,omitempty"`
	HeldUp        string                `yaml:"held_up,omitempty"`
	Withheld      map[string]string     `yaml:"withheld,omitempty"`
	WithheldCount int                   `yaml:"withheld_count,omitempty"`
	Inherited     map[string]string     `yaml:"inherited,omitempty"`
	Review        reviewNote            `yaml:"review"`
	Discussion    string                `yaml:"discussion,omitempty"`
}

// bucketNote is review.yml's link and impact text for one bucket.
type bucketNote struct {
	Issue  string `yaml:"issue,omitempty"`
	Impact string `yaml:"impact,omitempty"`
}

// reviewNote says when and where the report was shared with the maintainers.
type reviewNote struct {
	Shared string `yaml:"shared"`
	Where  string `yaml:"where"`
}
