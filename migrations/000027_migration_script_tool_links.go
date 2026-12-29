package migrations

import (
	"bbs-go/internal/models"

	"github.com/mlogclub/simple/sqls"
)

func migrate_add_tool_links() error {
	return sqls.DB().AutoMigrate(&models.ToolLink{})
}
