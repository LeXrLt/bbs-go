package services

import (
	"errors"
	"strings"
	"unicode"
	"unicode/utf8"

	"bbs-go/internal/models"
	"bbs-go/internal/models/constants"

	"github.com/mlogclub/simple/common/dates"
	"github.com/mlogclub/simple/sqls"
	"gorm.io/gorm"
	"gorm.io/gorm/clause"
)

var (
	ErrToolCategoryInvalid   = errors.New("invalid tool category")
	ErrToolCategoryDuplicate = errors.New("duplicate tool category")
	ErrToolCategoryUsed      = errors.New("tool category in use")
	ErrToolCategoryChanged   = errors.New("tool category unavailable or required")
)

type ToolCategoryOption struct {
	ID   int64  `json:"id"`
	Name string `json:"name"`
}

type ToolCategoryRow struct {
	ToolCategoryOption
	Status    int   `json:"status"`
	SortNo    int   `json:"sortNo"`
	ToolCount int64 `json:"toolCount"`
}

// Never accept a dictionary type or parent from a tool manager.
func toolCategoryQuery(db *gorm.DB) *gorm.DB {
	typeID := db.Model(&models.DictType{}).Select("id").Where("code = ?", constants.ToolCategoryDictCode)
	return db.Model(&models.Dict{}).Where("type_id = (?) AND parent_id = 0", typeID)
}

func activeToolCategories() ([]ToolCategoryOption, error) {
	rows := []ToolCategoryOption{}
	err := toolCategoryQuery(sqls.DB()).Select("id, name").Where("status = ?", constants.StatusOk).
		Order("sort_no, id").Scan(&rows).Error
	return rows, err
}

func ListToolCategories() ([]ToolCategoryRow, error) {
	rows := []ToolCategoryRow{}
	err := toolCategoryQuery(sqls.DB()).Select(`id, name, status, sort_no,
		(SELECT COUNT(*) FROM t_tool_link WHERE category_id = t_dict.id) AS tool_count`).
		Order("sort_no, id").Scan(&rows).Error
	return rows, err
}

// Lock the dictionary before checking membership. Tool submissions can share the
// lock, but a concurrent disable/delete must wait until the link has been saved.
func withToolCategoryDict(strength string, fn func(*gorm.DB, int64) error) error {
	return sqls.DB().Transaction(func(tx *gorm.DB) error {
		var dict models.DictType
		if err := tx.Clauses(clause.Locking{Strength: strength}).Select("id").
			Where("code = ?", constants.ToolCategoryDictCode).Take(&dict).Error; err != nil {
			return err
		}
		return fn(tx, dict.Id)
	})
}

func validateToolCategory(tx *gorm.DB, typeID, id int64) error {
	query := tx.Model(&models.Dict{}).Where("type_id = ? AND parent_id = 0 AND status = ?", typeID, constants.StatusOk)
	if id != 0 {
		query = query.Where("id = ?", id)
	}
	var count int64
	if err := query.Count(&count).Error; err != nil {
		return err
	}
	// Unconfigured sites retain the original publishing flow.
	if (id == 0 && count != 0) || (id != 0 && count == 0) {
		return ErrToolCategoryChanged
	}
	return nil
}

func SaveToolCategory(id int64, name string, status int) error {
	name = strings.TrimSpace(name)
	if name == "" || utf8.RuneCountInString(name) > 20 || strings.IndexFunc(name, unicode.IsControl) >= 0 ||
		name == "未分类" || name == "全部分类" || strings.EqualFold(name, "Uncategorized") || strings.EqualFold(name, "All categories") ||
		(status != 0 && status != 1) || id < 0 {
		return ErrToolCategoryInvalid
	}
	return withToolCategoryDict("UPDATE", func(tx *gorm.DB, typeID int64) error {
		var entries []models.Dict
		if err := tx.Select("id, name, sort_no").Where("type_id = ?", typeID).Find(&entries).Error; err != nil {
			return err
		}
		next := 1
		for _, entry := range entries {
			if entry.Id != id && strings.EqualFold(entry.Name, name) {
				return ErrToolCategoryDuplicate
			}
			next = max(next, entry.SortNo+1)
		}
		now := dates.NowTimestamp()
		if id == 0 {
			return tx.Create(&models.Dict{TypeId: typeID, Name: name, Status: status, SortNo: next, CreateTime: now, UpdateTime: now}).Error
		}
		return toolMutationResult(tx.Model(&models.Dict{}).Where("type_id = ? AND parent_id = 0 AND id = ?", typeID, id).
			Updates(map[string]any{"name": name, "status": status, "update_time": now}))
	})
}

func DeleteToolCategory(id int64) error {
	return withToolCategoryDict("UPDATE", func(tx *gorm.DB, typeID int64) error {
		var count int64
		if err := tx.Model(&models.ToolLink{}).Where("category_id = ?", id).Count(&count).Error; err != nil {
			return err
		}
		if count > 0 {
			return ErrToolCategoryUsed
		}
		return toolMutationResult(tx.Where("type_id = ? AND parent_id = 0 AND id = ?", typeID, id).Delete(&models.Dict{}))
	})
}

func SortToolCategories(ids []int64) error {
	return withToolCategoryDict("UPDATE", func(tx *gorm.DB, typeID int64) error {
		var count int64
		if err := tx.Model(&models.Dict{}).Where("type_id = ? AND parent_id = 0", typeID).Count(&count).Error; err != nil {
			return err
		}
		if len(ids) == 0 || int64(len(ids)) != count {
			return ErrToolCategoryChanged
		}
		seen := make(map[int64]bool, len(ids))
		for i, id := range ids {
			if seen[id] {
				return ErrToolCategoryChanged
			}
			seen[id] = true
			if err := toolMutationResult(tx.Model(&models.Dict{}).Where("type_id = ? AND parent_id = 0 AND id = ?", typeID, id).
				Update("sort_no", i+1)); err != nil {
				return err
			}
		}
		return nil
	})
}
