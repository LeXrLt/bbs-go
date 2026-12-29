package migrations

import (
	"bbs-go/internal/models"
	"github.com/mlogclub/simple/sqls"
)

func migrate_hosted_tools() error {
	return sqls.DB().AutoMigrate(&models.ToolLink{}, &models.ToolVersion{})
}
