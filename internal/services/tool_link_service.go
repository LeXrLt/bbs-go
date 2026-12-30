package services

import (
	"errors"
	"strings"
	"unicode/utf8"

	"bbs-go/internal/models"
	"bbs-go/internal/models/constants"
	"bbs-go/internal/permissions"
	"bbs-go/internal/pkg/idcodec"

	"github.com/mlogclub/simple/common/dates"
	"github.com/mlogclub/simple/sqls"
	"gorm.io/gorm"
)

var (
	ErrToolInvalid   = errors.New("invalid tool details")
	ErrToolForbidden = errors.New("tool operation not allowed")
)

// The owner and moderation state are never accepted from the editor form.
type ToolInput struct {
	CategoryID int64  `json:"categoryId"`
	Title      string `json:"title"`
	URL        string `json:"url"`
	Summary    string `json:"summary"`
}

type ToolAuthor struct {
	ID       string `json:"id"`
	Nickname string `json:"nickname"`
	Avatar   string `json:"avatar"`
}

type ToolItem struct {
	ToolInput
	Version      int64      `json:"version"`
	ArtifactType string     `json:"artifactType"`
	ID           string     `json:"id"`
	Author       ToolAuthor `json:"author"`
	Mine         bool       `json:"mine"`
	Hidden       bool       `json:"hidden"`
	UpdateTime   int64      `json:"updateTime"`
}

type ToolDirectory struct {
	Categories []ToolCategoryOption `json:"categories"`
	Items      []ToolItem           `json:"items"`
	CanManage  bool                 `json:"canManage"`
}

func canManageTools(user *models.User) bool {
	return PermissionService.HasPermission(user, permissions.PermissionToolManage.Code)
}

func ListTools(user *models.User) (ToolDirectory, error) {
	result := ToolDirectory{Items: []ToolItem{}, CanManage: canManageTools(user)}
	categories, err := activeToolCategories()
	if err != nil {
		return result, err
	}
	result.Categories = categories
	enabled := make(map[int64]bool, len(categories))
	for _, category := range categories {
		enabled[category.ID] = true
	}
	var rows []struct {
		models.ToolLink
		Nickname string
		Avatar   string
	}
	// Only project public profile fields. Hidden links must not reach other users.
	query := sqls.DB().Model(&models.ToolLink{}).
		Select("t_tool_link.*, author.nickname, author.avatar").
		Joins("LEFT JOIN t_user AS author ON author.id = t_tool_link.user_id AND author.status = ?", constants.StatusOk)
	if !result.CanManage {
		query = query.Where("t_tool_link.hidden = ? OR t_tool_link.user_id = ?", false, user.Id)
	}
	if err := query.Order("t_tool_link.update_time DESC, t_tool_link.id DESC").Scan(&rows).Error; err != nil {
		return result, err
	}
	for _, row := range rows {
		// A disabled category is only hidden from the directory; re-enabling it restores the association.
		if !enabled[row.CategoryId] {
			row.CategoryId = 0
		}
		if row.Version > 0 {
			row.Url = "/tools/app/" + idcodec.Encode(row.Id)
		}
		result.Items = append(result.Items, ToolItem{
			Version: row.Version, ArtifactType: row.ArtifactType,
			ID: idcodec.Encode(row.Id), Mine: row.UserId == user.Id, Hidden: row.Hidden, UpdateTime: row.UpdateTime,
			ToolInput: ToolInput{CategoryID: row.CategoryId, Title: row.Title, URL: row.Url, Summary: row.Summary},
			Author:    ToolAuthor{ID: idcodec.Encode(row.UserId), Nickname: row.Nickname, Avatar: row.Avatar},
		})
	}
	return result, nil
}

func normalizeToolDetails(input *ToolInput) bool {
	input.Title, input.Summary = strings.TrimSpace(input.Title), strings.TrimSpace(input.Summary)
	return input.Title != "" && utf8.RuneCountInString(input.Title) <= 30 && !strings.ContainsAny(input.Title, "\x00\r\n") &&
		input.Summary != "" && utf8.RuneCountInString(input.Summary) <= 100 && !strings.ContainsRune(input.Summary, 0)
}

func SaveTool(user *models.User, id int64, input ToolInput) error {
	link := strings.TrimSpace(input.URL)
	if !normalizeToolDetails(&input) || len(link) > 2048 || !validSiteDestination(link) {
		return ErrToolInvalid
	}
	title, summary := input.Title, input.Summary
	canManage := id != 0 && canManageTools(user)
	return withToolCategoryDict("SHARE", func(tx *gorm.DB, typeID int64) error {
		if err := validateToolCategory(tx, typeID, input.CategoryID); err != nil {
			return err
		}
		now := dates.NowTimestamp()
		if id == 0 {
			return tx.Create(&models.ToolLink{
				UserId: user.Id, CategoryId: input.CategoryID, Title: title, Url: link, Summary: summary, CreateTime: now, UpdateTime: now,
			}).Error
		}
		// Apply the owner check in the mutation itself. Editing never republishes a hidden entry.
		query := tx.Model(&models.ToolLink{}).Where("id = ? AND version = 0", id)
		if !canManage {
			query = query.Where("user_id = ?", user.Id)
		}
		changes := map[string]any{"title": title, "url": link, "summary": summary, "update_time": now}
		if input.CategoryID != 0 {
			changes["category_id"] = input.CategoryID
		}
		return toolMutationResult(query.Updates(changes))
	})
}

func DeleteTool(user *models.User, id int64) error {
	// Moderators can take down someone else's link, not permanently delete it.
	var expired []string
	err := sqls.DB().Transaction(func(tx *gorm.DB) error {
		tool, err := lockOwnTool(tx, user.Id, id)
		if err != nil {
			return err
		}
		if tool.Version > 0 {
			expired, err = removeToolVersions(tx, id, tool.Version)
			if err != nil {
				return err
			}
		}
		return toolMutationResult(tx.Where("id = ? AND user_id = ?", id, user.Id).Delete(&models.ToolLink{}))
	})
	if err == nil {
		deleteToolFiles(expired)
	}
	return err
}

func SetToolHidden(user *models.User, id int64, hidden bool) error {
	if !canManageTools(user) {
		return ErrToolForbidden
	}
	return toolMutationResult(sqls.DB().Model(&models.ToolLink{}).Where("id = ?", id).Update("hidden", hidden))
}

func toolMutationResult(tx *gorm.DB) error {
	if tx.Error != nil {
		return tx.Error
	}
	if tx.RowsAffected == 0 {
		return gorm.ErrRecordNotFound
	}
	return nil
}
