package migrations

import (
	"bbs-go/internal/models"
	"bbs-go/internal/models/constants"
	"bbs-go/internal/pkg/config"
	"encoding/json"
	"errors"
	"strings"

	"github.com/mlogclub/simple/common/dates"
	"github.com/mlogclub/simple/sqls"
	"gorm.io/gorm"
)

func migrate_add_kalshi_reports() error {
	if err := sqls.DB().AutoMigrate(&models.KalshiReport{}, &models.KalshiReportRevision{}); err != nil {
		return err
	}
	return installSiteNav(addKalshiSiteNav)
}

func installSiteNav(addNav func(string) (string, bool, error)) error {
	return sqls.WithTransaction(func(ctx *sqls.TxContext) error {
		var nav models.SysConfig
		err := ctx.Tx.Where("key = ?", constants.SysConfigSiteNavs).Take(&nav).Error
		if errors.Is(err, gorm.ErrRecordNotFound) {
			value, _, err := addNav("")
			if err != nil {
				return err
			}
			name, description := calendarSiteNavMeta()
			now := dates.NowTimestamp()
			return ctx.Tx.Create(&models.SysConfig{Key: constants.SysConfigSiteNavs, Value: value, Name: name, Description: description, CreateTime: now, UpdateTime: now}).Error
		}
		if err != nil {
			return err
		}
		value, changed, err := addNav(nav.Value)
		if err != nil {
			return err
		}
		if !changed {
			return nil
		}
		return updateSiteNavsValue(ctx.Tx, &nav, value)
	})
}

func addKalshiSiteNav(value string) (string, bool, error) {
	title := "Kalshi 合约"
	if siteNavLanguage() != config.LanguageZhCN {
		title = "Kalshi Markets"
	}
	return insertSiteNav(value, title, "/kalshi", "/daily-review")
}

func insertSiteNav(value, title, path, after string) (string, bool, error) {
	navs := make([]rawSiteNav, 0)
	if strings.TrimSpace(value) != "" {
		if err := json.Unmarshal([]byte(value), &navs); err != nil || navs == nil {
			return value, false, errInvalidSiteNavs
		}
	}
	for _, nav := range navs {
		if nav == nil {
			return value, false, errInvalidSiteNavs
		}
		found, err := rawSiteNavContainsURL(nav, path)
		if err != nil {
			return value, false, errInvalidSiteNavs
		}
		if found {
			return value, false, nil
		}
	}
	titleJSON, err := json.Marshal(title)
	if err != nil {
		return value, false, err
	}
	pathJSON, err := json.Marshal(path)
	if err != nil {
		return value, false, err
	}
	entry := rawSiteNav{"title": titleJSON, "url": pathJSON}
	index := len(navs)
	for i, nav := range navs {
		url, err := rawSiteNavURL(nav)
		if err != nil {
			return value, false, errInvalidSiteNavs
		}
		if url == after {
			index = i + 1
			break
		}
	}
	navs = append(navs, nil)
	copy(navs[index+1:], navs[index:])
	navs[index] = entry
	result, err := json.Marshal(navs)
	return string(result), true, err
}
