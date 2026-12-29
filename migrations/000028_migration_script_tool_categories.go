package migrations

import (
	"bbs-go/internal/models"
	"bbs-go/internal/models/constants"

	"github.com/mlogclub/simple/common/dates"
	"github.com/mlogclub/simple/sqls"
)

func migrate_tool_categories() error {
	db := sqls.DB()
	if err := db.AutoMigrate(&models.ToolLink{}); err != nil {
		return err
	}
	// The site chooses its own taxonomy. Don't overwrite the administrator's entries on upgrade.
	now := dates.NowTimestamp()
	return db.Where("code = ?", constants.ToolCategoryDictCode).FirstOrCreate(&models.DictType{
		Code: constants.ToolCategoryDictCode, Name: "工具分类", CreateTime: now, UpdateTime: now,
	}).Error
}
