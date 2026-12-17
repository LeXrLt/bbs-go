package models

// Only complete deliveries are stored. The original snowflake stays a string on the wire.
type TruthPost struct {
	PostID   string `gorm:"size:24;primaryKey;index:idx_truth_feed,priority:2"`
	PostedMS int64  `gorm:"not null;index:idx_truth_feed,priority:1"`
	Version  int64  `gorm:"not null"`
	Payload  string `gorm:"type:text;not null"`
}
