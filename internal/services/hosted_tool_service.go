package services

import (
	"bytes"
	"crypto/rand"
	"errors"
	"io"
	"log/slog"
	"os"
	"path/filepath"
	"strings"
	"unicode"
	"unicode/utf8"

	"bbs-go/internal/models"

	"github.com/mlogclub/simple/common/dates"
	"github.com/mlogclub/simple/sqls"
	"golang.org/x/net/html"
	"gorm.io/gorm"
	"gorm.io/gorm/clause"
)

const (
	MaxToolBytes     = 10 << 20
	keepToolVersions = 5
	// The existing /app/data volume is private, unlike /app/res/uploads.
	toolDirectory = "data/tools"
)

var ErrToolVersionChanged = errors.New("tool version changed")

type HostedToolInput struct {
	ToolInput
	Filename string `json:"filename"`
	Version  int64  `json:"version"`
}

type HostedTool struct {
	Title   string               `json:"title"`
	HTML    string               `json:"html"`
	Version int64                `json:"version"`
	Latest  int64                `json:"latest"`
	Hidden  bool                 `json:"hidden"`
	History []models.ToolVersion `json:"history,omitempty"`
}

// This is a format check, not a sanitizer. All tool code remains untrusted.
func validToolFile(name string, content []byte) bool {
	ext := strings.ToLower(filepath.Ext(name))
	if (ext != ".html" && ext != ".htm") || len(name) > 255 || strings.ContainsAny(name, `/\`) || strings.IndexFunc(name, unicode.IsControl) >= 0 ||
		len(content) == 0 || len(content) > MaxToolBytes || !utf8.Valid(content) || bytes.IndexByte(content, 0) >= 0 {
		return false
	}
	doc := bytes.TrimSpace(bytes.TrimPrefix(content, []byte("\xef\xbb\xbf")))
	if len(doc) == 0 || doc[0] != '<' {
		return false
	}
	tokenizer := html.NewTokenizer(bytes.NewReader(doc))
	for {
		switch tokenizer.Next() {
		case html.CommentToken, html.DoctypeToken:
		case html.TextToken:
			if len(bytes.TrimSpace(tokenizer.Text())) != 0 {
				return false
			}
		case html.StartTagToken:
			return true
		default:
			return false
		}
	}
}

func lockOwnTool(tx *gorm.DB, userID, id int64) (models.ToolLink, error) {
	var tool models.ToolLink
	err := tx.Clauses(clause.Locking{Strength: "UPDATE"}).Where("id = ? AND user_id = ?", id, userID).Take(&tool).Error
	return tool, err
}

func writeToolFile(source []byte) (string, error) {
	if err := os.MkdirAll(toolDirectory, 0700); err != nil {
		return "", err
	}
	key := rand.Text()
	path := filepath.Join(toolDirectory, key)
	file, err := os.OpenFile(path, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0600)
	if err != nil {
		return "", err
	}
	_, err = file.Write(source)
	if err == nil {
		err = file.Sync()
	}
	if closeErr := file.Close(); err == nil {
		err = closeErr
	}
	if err != nil {
		deleteToolFiles([]string{key})
		return "", err
	}
	return key, nil
}

func removeToolVersions(tx *gorm.DB, id, through int64) ([]string, error) {
	var keys []string
	if through <= 0 {
		return nil, nil
	}
	query := tx.Model(&models.ToolVersion{}).Where("tool_id = ? AND version <= ?", id, through)
	if err := query.Pluck("file_key", &keys).Error; err != nil {
		return nil, err
	}
	return keys, tx.Where("tool_id = ? AND version <= ?", id, through).Delete(&models.ToolVersion{}).Error
}

func deleteToolFiles(keys []string) {
	for _, key := range keys {
		if !filepath.IsLocal(key) || filepath.Base(key) != key || key == "." {
			continue
		}
		if err := os.Remove(filepath.Join(toolDirectory, key)); err != nil && !errors.Is(err, os.ErrNotExist) {
			slog.Error("cannot remove retired tool file", "error", err)
		}
	}
}

// Save immutable files before switching the current version. Never remove the
// previous file until the metadata transaction (including pruning) commits.
func SaveHostedTool(user *models.User, id int64, input HostedToolInput, source []byte) error {
	upload := input.Filename != "" || len(source) > 0
	if !normalizeToolDetails(&input.ToolInput) || input.URL != "" || id < 0 ||
		(id == 0 && (!upload || input.Version != 0)) || (upload && !validToolFile(input.Filename, source)) {
		return ErrToolInvalid
	}
	var newKey string
	var expired []string
	err := withToolCategoryDict("SHARE", func(tx *gorm.DB, typeID int64) error {
		if err := validateToolCategory(tx, typeID, input.CategoryID); err != nil {
			return err
		}
		var tool models.ToolLink
		if id > 0 {
			existing, err := lockOwnTool(tx, user.Id, id)
			if err != nil {
				return err
			}
			if existing.Version == 0 {
				return gorm.ErrRecordNotFound
			}
			if input.Version != existing.Version {
				return ErrToolVersionChanged
			}
			tool = existing
		}
		now := dates.NowTimestamp()
		tool.Title, tool.Summary, tool.UpdateTime = input.Title, input.Summary, now
		if input.CategoryID != 0 {
			tool.CategoryId = input.CategoryID
		}
		if upload {
			tool.Version++
		}
		if id == 0 {
			tool.UserId, tool.CreateTime = user.Id, now
			if err := tx.Create(&tool).Error; err != nil {
				return err
			}
		} else if err := toolMutationResult(tx.Model(&tool).Select("Title", "Summary", "CategoryId", "Version", "UpdateTime").Updates(&tool)); err != nil {
			return err
		}
		if !upload {
			return nil
		}
		key, err := writeToolFile(source)
		if err != nil {
			return err
		}
		newKey = key
		if err := tx.Create(&models.ToolVersion{ToolId: tool.Id, Version: tool.Version, FileKey: key, Filename: input.Filename, Size: int64(len(source)), CreateTime: now}).Error; err != nil {
			return err
		}
		expired, err = removeToolVersions(tx, tool.Id, tool.Version-keepToolVersions)
		return err
	})
	if err == nil {
		deleteToolFiles(expired)
	} else if newKey != "" {
		deleteToolFiles([]string{newKey})
	}
	return err
}

// Only the author can inspect previous versions. Hidden tools follow the same
// visibility rules as the directory, including on direct requests for content.
func ReadHostedTool(user *models.User, id, version int64) (HostedTool, error) {
	var result HostedTool
	canManage := canManageTools(user)
	err := sqls.DB().Transaction(func(tx *gorm.DB) error {
		var tool models.ToolLink
		if err := tx.Clauses(clause.Locking{Strength: "SHARE"}).Where("id = ? AND version > 0", id).Take(&tool).Error; err != nil {
			return err
		}
		mine := tool.UserId == user.Id
		if (tool.Hidden && !mine && !canManage) || (version != 0 && !mine) {
			return gorm.ErrRecordNotFound
		}
		if version == 0 {
			version = tool.Version
		}
		var record models.ToolVersion
		if err := tx.Where("tool_id = ? AND version = ?", id, version).Take(&record).Error; err != nil {
			return err
		}
		if mine {
			if err := tx.Select("version, filename, size, create_time").Where("tool_id = ?", id).Order("version DESC").Limit(keepToolVersions).Find(&result.History).Error; err != nil {
				return err
			}
		}
		file, err := os.OpenInRoot(toolDirectory, record.FileKey)
		if err != nil {
			return err
		}
		defer file.Close()
		content, err := io.ReadAll(io.LimitReader(file, MaxToolBytes+1))
		if err != nil {
			return err
		}
		if len(content) > MaxToolBytes || int64(len(content)) != record.Size {
			return errors.New("invalid stored tool size")
		}
		result.HTML = string(content)
		result.Title, result.Version, result.Latest, result.Hidden = tool.Title, version, tool.Version, tool.Hidden
		return nil
	})
	return result, err
}
