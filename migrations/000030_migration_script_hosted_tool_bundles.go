package migrations

import (
	"bbs-go/internal/models"

	"github.com/mlogclub/simple/sqls"
)

func migrate_hosted_tool_bundles() error {
	db := sqls.DB()
	if err := db.AutoMigrate(&models.ToolLink{}, &models.ToolVersion{}); err != nil {
		return err
	}
	// Migration 29 created hosted HTML rows before ArtifactType existed. Keep
	// those rows explicitly typed so future bundle rendering never treats them
	// as external links.
	if err := db.Exec("UPDATE t_tool_link SET artifact_type = 'html' WHERE version > 0 AND (artifact_type = '' OR artifact_type = 'link')").Error; err != nil {
		return err
	}
	return db.Exec("UPDATE t_tool_version SET artifact_type = 'html' WHERE artifact_type = '' OR artifact_type IS NULL").Error
}
