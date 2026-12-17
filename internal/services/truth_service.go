package services

import (
	"bbs-go/internal/models"
	"encoding/json"
	"errors"
	"net/url"
	"regexp"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/mlogclub/simple/sqls"
	"gorm.io/gorm"
	"gorm.io/gorm/clause"
)

type TruthAnalysis struct {
	Title       string   `json:"title"`
	Summary     string   `json:"summary"`
	Translation string   `json:"translation"`
	Meaning     string   `json:"meaning"`
	Stance      string   `json:"stance,omitempty"`
	Context     string   `json:"context,omitempty"`
	Tags        []string `json:"tags,omitempty"`
	Entities    []string `json:"entities,omitempty"`
	Important   bool     `json:"important"`
}

type TruthDelivery struct {
	ID            string         `json:"id"`
	Version       int64          `json:"version"`
	CreatedAt     time.Time      `json:"created_at"`
	URL           string         `json:"url"`
	PostType      string         `json:"post_type"`
	Content       string         `json:"content"`
	ArchiveURL    string         `json:"archive_url,omitempty"`
	ReferenceURL  string         `json:"reference_url,omitempty"`
	ReferenceText string         `json:"reference_text,omitempty"`
	Media         []string       `json:"media"`
	Analysis      *TruthAnalysis `json:"analysis,omitempty"`
}

var (
	ErrTruthInvalid  = errors.New("invalid or incomplete Truth Social delivery")
	ErrTruthConflict = errors.New("older or conflicting Truth Social version")
	truthID          = regexp.MustCompile(`^[0-9]{1,24}$`)
	truthRT          = regexp.MustCompile(`(?i)^RT:?\s+@[a-z0-9_.-]+(?:\s+|$)`)
	truthLinks       = regexp.MustCompile(`(?i)https?://\S+`)
	truthZone        = time.FixedZone("UTC+8", 8*3600)
)

func trustedTruthLink(s string, hosts ...string) bool {
	u, err := url.Parse(s)
	if err != nil || u.Scheme != "https" || u.User != nil || len(s) > 2048 || strings.ContainsAny(s, "\\ \t\r\n") {
		return false
	}
	for _, host := range hosts {
		if u.Host == host {
			return true
		}
	}
	return false
}

func (p *TruthDelivery) normalize() error {
	if !truthID.MatchString(p.ID) || p.URL != "https://truthsocial.com/@realDonaldTrump/"+p.ID || p.Version < 1 || p.Version > 9007199254740991 || p.CreatedAt.UnixMilli() <= 0 || p.CreatedAt.After(time.Now().Add(10*time.Minute)) {
		return ErrTruthInvalid
	}
	switch p.PostType {
	case "original", "repost", "quote":
	default:
		return ErrTruthInvalid
	}
	p.CreatedAt = p.CreatedAt.UTC()
	// An unavailable or untrusted optional attachment never blocks the post.
	if !trustedTruthLink(p.ReferenceURL, "truthsocial.com") {
		p.ReferenceURL = ""
	}
	if !trustedTruthLink(p.ArchiveURL, "www.trumpstruth.org", "trumpstruth.org") {
		p.ArchiveURL = ""
	}
	media := make([]string, 0)
	for _, link := range p.Media {
		if trustedTruthLink(link, "truth-archive.us-iad-1.linodeobjects.com", "static-assets-1.truthsocial.com", "truthsocial.com", "www.trumpstruth.org") {
			media = append(media, link)
		}
		if len(media) == 16 {
			break
		}
	}
	p.Media = media
	text := strings.TrimSpace(truthLinks.ReplaceAllString(truthRT.ReplaceAllString(strings.TrimSpace(p.Content), ""), ""))
	a := p.Analysis
	if a == nil {
		if text != "" {
			return ErrTruthInvalid
		}
		return nil
	}
	if strings.TrimSpace(a.Title) == "" || utf8.RuneCountInString(a.Title) > 160 || strings.TrimSpace(a.Meaning) == "" || strings.TrimSpace(a.Summary) == "" || (text != "" && strings.TrimSpace(a.Translation) == "") {
		return ErrTruthInvalid
	}
	for _, list := range [][]string{a.Tags, a.Entities} {
		if len(list) > 20 {
			return ErrTruthInvalid
		}
		for _, v := range list {
			if strings.TrimSpace(v) == "" || utf8.RuneCountInString(v) > 80 {
				return ErrTruthInvalid
			}
		}
	}
	return nil
}

func TruthSave(p TruthDelivery) (string, error) {
	if err := p.normalize(); err != nil {
		return "", err
	}
	body, err := json.Marshal(p)
	if err != nil {
		return "", err
	}
	row := models.TruthPost{PostID: p.ID, PostedMS: p.CreatedAt.UnixMilli(), Version: p.Version, Payload: string(body)}
	result := "created"
	err = sqls.DB().Transaction(func(tx *gorm.DB) error {
		insert := tx.Clauses(clause.OnConflict{DoNothing: true}).Create(&row)
		if insert.Error != nil || insert.RowsAffected > 0 {
			return insert.Error
		}
		// The version test and write are a single SQL statement, even under concurrent delivery.
		update := tx.Model(&models.TruthPost{}).Where("post_id = ? AND version < ?", row.PostID, row.Version).Updates(map[string]any{"version": row.Version, "payload": row.Payload, "posted_ms": row.PostedMS})
		if update.Error != nil {
			return update.Error
		}
		if update.RowsAffected > 0 {
			result = "updated"
			return nil
		}
		var current models.TruthPost
		if err := tx.Where("post_id = ?", p.ID).Take(&current).Error; err != nil {
			return err
		}
		if current.Payload != row.Payload {
			return ErrTruthConflict
		}
		result = "unchanged"
		return nil
	})
	return result, err
}

type TruthPage struct {
	Items []json.RawMessage `json:"items"`
	End   string            `json:"end"`
	Next  string            `json:"next"`
}

// Window boundaries are Beijing calendar days. A cursor never splits equal timestamps incorrectly.
func TruthList(end, cursor string) (TruthPage, error) {
	out := TruthPage{Items: []json.RawMessage{}}
	db := sqls.DB().Model(&models.TruthPost{})
	if end == "" {
		var latest []int64
		if err := db.Session(&gorm.Session{}).Order("posted_ms DESC").Limit(1).Pluck("posted_ms", &latest).Error; err != nil {
			return out, err
		}
		if len(latest) == 0 {
			return out, nil
		}
		end = time.UnixMilli(latest[0]).In(truthZone).Format(time.DateOnly)
	}
	day, err := time.ParseInLocation(time.DateOnly, end, truthZone)
	if err != nil {
		return out, ErrTruthInvalid
	}
	out.End = end
	q := db.Where("posted_ms >= ? AND posted_ms < ?", day.AddDate(0, 0, -13).UnixMilli(), day.AddDate(0, 0, 1).UnixMilli())
	if cursor != "" {
		ms, id, ok := strings.Cut(cursor, ":")
		stamp, err := strconv.ParseInt(ms, 10, 64)
		if !ok || err != nil || !truthID.MatchString(id) {
			return out, ErrTruthInvalid
		}
		q = q.Where("posted_ms < ? OR (posted_ms = ? AND post_id < ?)", stamp, stamp, id)
	}
	var rows []models.TruthPost
	const limit = 100
	if err := q.Order("posted_ms DESC, post_id DESC").Limit(limit + 1).Find(&rows).Error; err != nil {
		return out, err
	}
	if len(rows) > limit {
		rows = rows[:limit]
		last := rows[limit-1]
		out.Next = strconv.FormatInt(last.PostedMS, 10) + ":" + last.PostID
	}
	for _, row := range rows {
		out.Items = append(out.Items, json.RawMessage(row.Payload))
	}
	return out, nil
}
