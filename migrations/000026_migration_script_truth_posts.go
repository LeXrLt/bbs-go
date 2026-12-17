package migrations

import (
	"bbs-go/internal/models"
	"github.com/mlogclub/simple/sqls"
)

func migrate_add_truth_posts() error {
	if err := sqls.DB().AutoMigrate(&models.TruthPost{}); err != nil {
		return err
	}
	return installSiteNav(func(value string) (string, bool, error) {
		return insertSiteNav(value, "Truth Social", "/truth", "/kalshi")
	})
}
