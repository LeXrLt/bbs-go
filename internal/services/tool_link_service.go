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
	Title   string `json:"title"`
	URL     string `json:"url"`
	Summary string `json:"summary"`
}

type ToolAuthor struct {
	ID       string `json:"id"`
	Nickname string `json:"nickname"`
	Avatar   string `json:"avatar"`
}

type ToolItem struct {
	ToolInput
	ID         string     `json:"id"`
	Author     ToolAuthor `json:"author"`
	Mine       bool       `json:"mine"`
	Hidden     bool       `json:"hidden"`
	UpdateTime int64      `json:"updateTime"`
}

type ToolDirectory struct {
	Items     []ToolItem `json:"items"`
	CanManage bool       `json:"canManage"`
}

func canManageTools(user *models.User) bool {
	return PermissionService.HasPermission(user, permissions.PermissionToolManage.Code)
}

func ListTools(user *models.User) (ToolDirectory, error) {
	result := ToolDirectory{Items: []ToolItem{}, CanManage: canManageTools(user)}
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
		result.Items = append(result.Items, ToolItem{
			ID: idcodec.Encode(row.Id), Mine: row.UserId == user.Id, Hidden: row.Hidden, UpdateTime: row.UpdateTime,
			ToolInput: ToolInput{Title: row.Title, URL: row.Url, Summary: row.Summary},
			Author:    ToolAuthor{ID: idcodec.Encode(row.UserId), Nickname: row.Nickname, Avatar: row.Avatar},
		})
	}
	return result, nil
}

func SaveTool(user *models.User, id int64, input ToolInput) error {
	title, link, summary := strings.TrimSpace(input.Title), strings.TrimSpace(input.URL), strings.TrimSpace(input.Summary)
	if title == "" || utf8.RuneCountInString(title) > 30 || strings.ContainsAny(title, "\x00\r\n") ||
		summary == "" || utf8.RuneCountInString(summary) > 100 || strings.ContainsRune(summary, 0) ||
		len(link) > 2048 || !validSiteDestination(link) {
		return ErrToolInvalid
	}
	now := dates.NowTimestamp()
	if id == 0 {
		return sqls.DB().Create(&models.ToolLink{
			UserId: user.Id, Title: title, Url: link, Summary: summary, CreateTime: now, UpdateTime: now,
		}).Error
	}
	// Apply the owner check in the mutation itself. Editing never republishes a hidden entry.
	query := sqls.DB().Model(&models.ToolLink{}).Where("id = ?", id)
	if !canManageTools(user) {
		query = query.Where("user_id = ?", user.Id)
	}
	return toolMutationResult(query.Updates(map[string]any{
		"title": title, "url": link, "summary": summary, "update_time": now,
	}))
}

func DeleteTool(user *models.User, id int64) error {
	// Moderators can take down someone else's link, not permanently delete it.
	return toolMutationResult(sqls.DB().Where("id = ? AND user_id = ?", id, user.Id).Delete(&models.ToolLink{}))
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
