package services

import (
	"archive/zip"
	"bytes"
	"crypto/rand"
	"errors"
	"io"
	"log/slog"
	"os"
	"path"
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
	MaxToolBytes               = 10 << 20
	MaxToolBundleUploadBytes   = 20 << 20
	MaxToolBundleUnpackedBytes = 50 << 20
	MaxToolBundleFiles         = 500
	keepToolVersions           = 5
	// The existing /app/data volume is private, unlike /app/res/uploads.
	toolDirectory = "data/tools"

	ToolArtifactHTML   = "html"
	ToolArtifactBundle = "bundle"
)

var ErrToolVersionChanged = errors.New("tool version changed")

type HostedToolInput struct {
	ToolInput
	Filename     string `json:"filename"`
	Version      int64  `json:"version"`
	ArtifactType string `json:"artifactType"`
}

type HostedTool struct {
	Title        string               `json:"title"`
	HTML         string               `json:"html"`
	ArtifactType string               `json:"artifactType"`
	EntryPath    string               `json:"entryPath,omitempty"`
	Version      int64                `json:"version"`
	Latest       int64                `json:"latest"`
	Hidden       bool                 `json:"hidden"`
	History      []models.ToolVersion `json:"history,omitempty"`
}

type HostedToolAsset struct {
	File         *os.File
	Name         string
	Size         int64
	ArtifactType string
}

type preparedArtifact struct {
	key          string
	artifactType string
	entryPath    string
	size         int64
	fileCount    int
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

func normalizeBundlePath(name string) (string, bool) {
	name = strings.TrimSpace(strings.ReplaceAll(name, "\\", "/"))
	if name == "" || strings.HasPrefix(name, "/") || strings.ContainsRune(name, 0) || strings.IndexFunc(name, unicode.IsControl) >= 0 {
		return "", false
	}
	cleaned := path.Clean(name)
	if cleaned == "." || cleaned == ".." || strings.HasPrefix(cleaned, "../") || strings.HasPrefix(cleaned, "/") || strings.Contains(cleaned, ":") {
		return "", false
	}
	for _, part := range strings.Split(cleaned, "/") {
		if part == "" || part == "." || part == ".." {
			return "", false
		}
	}
	return cleaned, true
}

func validBundleFilename(name string) bool {
	return name != "" && len(name) <= 255 && !strings.ContainsAny(name, `/\\`) && strings.IndexFunc(name, unicode.IsControl) < 0 && strings.EqualFold(filepath.Ext(name), ".zip")
}

func bundleEntryPath(paths []string) (map[string]string, string, bool) {
	if len(paths) == 0 {
		return nil, "", false
	}
	for _, p := range paths {
		if p == "index.html" || p == "index.htm" {
			mapped := make(map[string]string, len(paths))
			for _, item := range paths {
				mapped[item] = item
			}
			return mapped, p, true
		}
	}
	prefix := strings.Split(paths[0], "/")[0]
	if prefix == "" {
		return nil, "", false
	}
	mapped := make(map[string]string, len(paths))
	for _, item := range paths {
		if !strings.HasPrefix(item, prefix+"/") {
			return nil, "", false
		}
		inner := strings.TrimPrefix(item, prefix+"/")
		if inner == "" {
			return nil, "", false
		}
		mapped[item] = inner
	}
	for _, entry := range []string{"index.html", "index.htm"} {
		for _, inner := range mapped {
			if inner == entry {
				return mapped, entry, true
			}
		}
	}
	return nil, "", false
}

func randomToolKey() (string, error) {
	for i := 0; i < 5; i++ {
		key := rand.Text()
		if key == "" || key == "." || filepath.Base(key) != key {
			continue
		}
		if _, err := os.Stat(filepath.Join(toolDirectory, key)); errors.Is(err, os.ErrNotExist) {
			return key, nil
		}
	}
	return "", errors.New("cannot allocate tool storage key")
}

func writeToolFile(source []byte) (string, error) {
	if err := os.MkdirAll(toolDirectory, 0700); err != nil {
		return "", err
	}
	key, err := randomToolKey()
	if err != nil {
		return "", err
	}
	filePath := filepath.Join(toolDirectory, key)
	file, err := os.OpenFile(filePath, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0600)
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

func writeBytesFile(filePath string, source []byte) error {
	file, err := os.OpenFile(filePath, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0600)
	if err != nil {
		return err
	}
	_, err = file.Write(source)
	if err == nil {
		err = file.Sync()
	}
	if closeErr := file.Close(); err == nil {
		err = closeErr
	}
	return err
}

func writeToolBundle(source []byte) (preparedArtifact, error) {
	if len(source) == 0 || len(source) > MaxToolBundleUploadBytes {
		return preparedArtifact{}, ErrToolInvalid
	}
	archive, err := zip.NewReader(bytes.NewReader(source), int64(len(source)))
	if err != nil {
		return preparedArtifact{}, ErrToolInvalid
	}
	if len(archive.File) > MaxToolBundleFiles {
		return preparedArtifact{}, ErrToolInvalid
	}

	type bundleFile struct {
		path string
		data []byte
		mode os.FileMode
	}
	files := make([]bundleFile, 0, len(archive.File))
	paths := make([]string, 0, len(archive.File))
	seen := make(map[string]struct{}, len(archive.File))
	var total int64
	for _, item := range archive.File {
		name, ok := normalizeBundlePath(item.Name)
		if !ok {
			return preparedArtifact{}, ErrToolInvalid
		}
		if item.FileInfo().IsDir() || strings.HasSuffix(item.Name, "/") {
			continue
		}
		if item.Mode()&os.ModeType != 0 {
			return preparedArtifact{}, ErrToolInvalid
		}
		if _, exists := seen[name]; exists || item.UncompressedSize64 > MaxToolBytes {
			return preparedArtifact{}, ErrToolInvalid
		}
		seen[name] = struct{}{}
		total += int64(item.UncompressedSize64)
		if total > MaxToolBundleUnpackedBytes {
			return preparedArtifact{}, ErrToolInvalid
		}
		reader, err := item.Open()
		if err != nil {
			return preparedArtifact{}, ErrToolInvalid
		}
		data, readErr := io.ReadAll(io.LimitReader(reader, MaxToolBytes+1))
		closeErr := reader.Close()
		if readErr != nil || closeErr != nil || len(data) > MaxToolBytes || int64(len(data)) != int64(item.UncompressedSize64) {
			return preparedArtifact{}, ErrToolInvalid
		}
		files = append(files, bundleFile{path: name, data: data, mode: item.Mode()})
		paths = append(paths, name)
	}
	mapped, entryPath, ok := bundleEntryPath(paths)
	if !ok {
		return preparedArtifact{}, ErrToolInvalid
	}
	var entryData []byte
	for _, item := range files {
		if mapped[item.path] == entryPath {
			entryData = item.data
			break
		}
	}
	if !validToolFile(entryPath, entryData) {
		return preparedArtifact{}, ErrToolInvalid
	}

	if err := os.MkdirAll(toolDirectory, 0700); err != nil {
		return preparedArtifact{}, err
	}
	key, err := randomToolKey()
	if err != nil {
		return preparedArtifact{}, err
	}
	root := filepath.Join(toolDirectory, key)
	if err := os.Mkdir(root, 0700); err != nil {
		return preparedArtifact{}, err
	}
	cleanup := true
	defer func() {
		if cleanup {
			deleteToolFiles([]string{key})
		}
	}()
	for _, item := range files {
		destination := filepath.Join(root, filepath.FromSlash(mapped[item.path]))
		if err := os.MkdirAll(filepath.Dir(destination), 0700); err != nil {
			return preparedArtifact{}, err
		}
		if err := writeBytesFile(destination, item.data); err != nil {
			return preparedArtifact{}, err
		}
	}
	cleanup = false
	return preparedArtifact{key: key, artifactType: ToolArtifactBundle, entryPath: entryPath, size: total, fileCount: len(files)}, nil
}

func lockOwnTool(tx *gorm.DB, userID, id int64) (models.ToolLink, error) {
	var tool models.ToolLink
	err := tx.Clauses(clause.Locking{Strength: "UPDATE"}).Where("id = ? AND user_id = ?", id, userID).Take(&tool).Error
	return tool, err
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
		if !filepath.IsLocal(key) || filepath.Base(key) != key || key == "." || key == "" {
			continue
		}
		if err := os.RemoveAll(filepath.Join(toolDirectory, key)); err != nil && !errors.Is(err, os.ErrNotExist) {
			slog.Error("cannot remove retired tool file", "error", err)
		}
	}
}

func normalizeArtifactType(value string) string {
	switch strings.ToLower(strings.TrimSpace(value)) {
	case ToolArtifactHTML:
		return ToolArtifactHTML
	case ToolArtifactBundle, "zip", "folder":
		return ToolArtifactBundle
	default:
		return ""
	}
}

func storedArtifactType(value string) string {
	if value == ToolArtifactBundle {
		return ToolArtifactBundle
	}
	return ToolArtifactHTML
}

// Save immutable files before switching the current version. Never remove the
// previous file until the metadata transaction (including pruning) commits.
func SaveHostedTool(user *models.User, id int64, input HostedToolInput, source []byte) error {
	upload := input.Filename != "" || len(source) > 0
	artifactType := normalizeArtifactType(input.ArtifactType)
	if upload && artifactType == "" {
		if strings.EqualFold(filepath.Ext(input.Filename), ".zip") {
			artifactType = ToolArtifactBundle
		} else {
			artifactType = ToolArtifactHTML
		}
	}
	if !normalizeToolDetails(&input.ToolInput) || input.URL != "" || id < 0 ||
		(id == 0 && (!upload || input.Version != 0)) ||
		(upload && ((artifactType == ToolArtifactHTML && !validToolFile(input.Filename, source)) ||
			(artifactType == ToolArtifactBundle && (!validBundleFilename(input.Filename) || len(source) > MaxToolBundleUploadBytes)))) ||
		(!upload && input.ArtifactType != "") {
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
			tool.ArtifactType = artifactType
		}
		if id == 0 {
			tool.UserId, tool.CreateTime = user.Id, now
			if !upload {
				tool.ArtifactType = "link"
			}
			if err := tx.Create(&tool).Error; err != nil {
				return err
			}
		} else if err := toolMutationResult(tx.Model(&tool).Select("Title", "Summary", "CategoryId", "Version", "ArtifactType", "UpdateTime").Updates(&tool)); err != nil {
			return err
		}
		if !upload {
			return nil
		}
		var artifact preparedArtifact
		var err error
		switch artifactType {
		case ToolArtifactBundle:
			artifact, err = writeToolBundle(source)
		default:
			newKey, err = writeToolFile(source)
			artifact = preparedArtifact{key: newKey, artifactType: ToolArtifactHTML, entryPath: input.Filename, size: int64(len(source)), fileCount: 1}
		}
		if err != nil {
			return err
		}
		newKey = artifact.key
		if err := tx.Create(&models.ToolVersion{
			ToolId: tool.Id, Version: tool.Version, FileKey: artifact.key, Filename: input.Filename,
			ArtifactType: artifact.artifactType, EntryPath: artifact.entryPath, Size: artifact.size, FileCount: artifact.fileCount, CreateTime: now,
		}).Error; err != nil {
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

func resolveHostedTool(user *models.User, id, version int64) (models.ToolLink, models.ToolVersion, []models.ToolVersion, error) {
	var tool models.ToolLink
	var record models.ToolVersion
	var history []models.ToolVersion
	canManage := canManageTools(user)
	err := sqls.DB().Transaction(func(tx *gorm.DB) error {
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
		if err := tx.Where("tool_id = ? AND version = ?", id, version).Take(&record).Error; err != nil {
			return err
		}
		if mine {
			if err := tx.Select("version, filename, artifact_type, entry_path, size, file_count, create_time").Where("tool_id = ?", id).Order("version DESC").Limit(keepToolVersions).Find(&history).Error; err != nil {
				return err
			}
		}
		return nil
	})
	return tool, record, history, err
}

func openStoredArtifact(record models.ToolVersion, assetPath string) (*os.File, os.FileInfo, error) {
	artifactType := storedArtifactType(record.ArtifactType)
	if artifactType == ToolArtifactBundle {
		cleaned, ok := normalizeBundlePath(assetPath)
		if !ok {
			return nil, nil, ErrToolInvalid
		}
		file, err := os.OpenInRoot(toolDirectory, filepath.Join(record.FileKey, filepath.FromSlash(cleaned)))
		if err != nil {
			return nil, nil, err
		}
		info, err := file.Stat()
		if err != nil || info.IsDir() || info.Size() > MaxToolBytes {
			file.Close()
			if err == nil {
				err = errors.New("invalid stored tool asset")
			}
			return nil, nil, err
		}
		return file, info, nil
	}
	file, err := os.OpenInRoot(toolDirectory, record.FileKey)
	if err != nil {
		return nil, nil, err
	}
	info, err := file.Stat()
	if err != nil || info.IsDir() || info.Size() > MaxToolBytes {
		file.Close()
		if err == nil {
			err = errors.New("invalid stored tool file")
		}
		return nil, nil, err
	}
	return file, info, nil
}

// Only the author can inspect previous versions. Hidden tools follow the same
// visibility rules as the directory, including on direct requests for content.
func ReadHostedTool(user *models.User, id, version int64) (HostedTool, error) {
	tool, record, history, err := resolveHostedTool(user, id, version)
	if err != nil {
		return HostedTool{}, err
	}
	artifactType := storedArtifactType(record.ArtifactType)
	result := HostedTool{
		Title: tool.Title, ArtifactType: artifactType, EntryPath: record.EntryPath,
		Version: record.Version, Latest: tool.Version, Hidden: tool.Hidden, History: history,
	}
	if artifactType == ToolArtifactHTML {
		file, info, err := openStoredArtifact(record, record.EntryPath)
		if err != nil {
			return HostedTool{}, err
		}
		defer file.Close()
		content, err := io.ReadAll(io.LimitReader(file, MaxToolBytes+1))
		if err != nil || len(content) > MaxToolBytes || int64(len(content)) != info.Size() {
			if err == nil {
				err = errors.New("invalid stored tool size")
			}
			return HostedTool{}, err
		}
		result.HTML = string(content)
	}
	return result, nil
}

func OpenHostedToolAsset(user *models.User, id, version int64, assetPath string) (HostedToolAsset, error) {
	_, record, _, err := resolveHostedTool(user, id, version)
	if err != nil {
		return HostedToolAsset{}, err
	}
	artifactType := storedArtifactType(record.ArtifactType)
	if artifactType == ToolArtifactBundle {
		assetPath = strings.TrimPrefix(strings.ReplaceAll(assetPath, "\\", "/"), "/")
		if assetPath == "" {
			assetPath = record.EntryPath
		}
	} else {
		assetPath = record.EntryPath
	}
	file, info, err := openStoredArtifact(record, assetPath)
	if err != nil {
		return HostedToolAsset{}, err
	}
	return HostedToolAsset{File: file, Name: filepath.Base(assetPath), Size: info.Size(), ArtifactType: artifactType}, nil
}
