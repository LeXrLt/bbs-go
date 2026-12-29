package services

import (
	"bbs-go/internal/models"
	"fmt"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/glebarez/sqlite"
	"github.com/mlogclub/simple/sqls"
	"gorm.io/gorm"
	"gorm.io/gorm/logger"
	"gorm.io/gorm/schema"
)

func TestDailyReviewTypesUseStableDisplayOrder(t *testing.T) {
	want := []string{"focus", "shareholding", "announcements", "movers", "buybacks", "shorts", "prosus"}
	types := DailyReviewService.Types()
	if len(types) != len(want) {
		t.Fatalf("types length = %d, want %d", len(types), len(want))
	}
	for i, kind := range want {
		if types[i].Kind != kind {
			t.Fatalf("types[%d].Kind = %q, want %q", i, types[i].Kind, kind)
		}
	}
	if types[0].Label != "重点公司变化" || types[1].Label != "增持" || types[3].Label != "涨跌幅" {
		t.Fatalf("unexpected display labels: %#v", types)
	}
}

func TestDailyReviewSaveIsIdempotentAndCreatesRevisionOnChange(t *testing.T) {
	db := setupDailyReviewServiceTestDB(t)
	reportDate := mustDailyReviewDate(t, "2026-10-28")
	first := "# 港股增持\n\n| 公司 | 金额 |\n| --- | --- |\n| A | 1 |"

	created, err := DailyReviewService.Save(reportDate, "shareholding", first)
	if err != nil {
		t.Fatalf("create daily review: %v", err)
	}
	if created.Result != "created" {
		t.Fatalf("create result = %q", created.Result)
	}
	unchanged, err := DailyReviewService.Save(reportDate, "shareholding", first)
	if err != nil {
		t.Fatalf("repeat daily review: %v", err)
	}
	if unchanged.Result != "unchanged" {
		t.Fatalf("repeat result = %q", unchanged.Result)
	}

	updated, err := DailyReviewService.Save(reportDate, "shareholding", first+"\n| B | 2 |")
	if err != nil {
		t.Fatalf("update daily review: %v", err)
	}
	if updated.Result != "updated" {
		t.Fatalf("update result = %q", updated.Result)
	}

	var revisionCount int64
	if err := db.Model(&models.DailyReviewReportRevision{}).Count(&revisionCount).Error; err != nil {
		t.Fatalf("count revisions: %v", err)
	}
	if revisionCount != 1 {
		t.Fatalf("revision count = %d, want 1", revisionCount)
	}
	var revision models.DailyReviewReportRevision
	if err := db.First(&revision).Error; err != nil {
		t.Fatalf("load revision: %v", err)
	}
	if revision.Markdown != first+"\n" || revision.ContentHash == "" || revision.Title != "港股增持" {
		t.Fatalf("unexpected revision: %#v", revision)
	}
}

func TestDailyReviewSaveConcurrentSameContentIsIdempotent(t *testing.T) {
	db := setupDailyReviewServiceTestDB(t)
	reportDate := mustDailyReviewDate(t, "2026-10-28")
	results, errs := saveDailyReviewsConcurrently(reportDate, "focus", []string{
		"# 重点公司\n\n【公司A】",
		"# 重点公司\n\n【公司A】",
	})
	for _, err := range errs {
		if err != nil {
			t.Fatalf("concurrent save: %v", err)
		}
	}
	resultCounts := map[string]int{}
	for _, result := range results {
		resultCounts[result.Result]++
	}
	if resultCounts["created"] != 1 || resultCounts["unchanged"] != 1 {
		t.Fatalf("unexpected concurrent results: %#v", results)
	}
	var reportCount, revisionCount int64
	if err := db.Model(&models.DailyReviewReport{}).Count(&reportCount).Error; err != nil {
		t.Fatalf("count reports: %v", err)
	}
	if err := db.Model(&models.DailyReviewReportRevision{}).Count(&revisionCount).Error; err != nil {
		t.Fatalf("count revisions: %v", err)
	}
	if reportCount != 1 || revisionCount != 0 {
		t.Fatalf("report count=%d revision count=%d", reportCount, revisionCount)
	}
}

func TestDailyReviewSaveConcurrentDifferentContentKeepsRevision(t *testing.T) {
	db := setupDailyReviewServiceTestDB(t)
	reportDate := mustDailyReviewDate(t, "2026-10-28")
	contents := []string{
		"# 重点公司\n\n【公司A】",
		"# 重点公司\n\n【公司B】",
	}
	results, errs := saveDailyReviewsConcurrently(reportDate, "focus", contents)
	for _, err := range errs {
		if err != nil {
			t.Fatalf("concurrent save: %v", err)
		}
	}
	resultCounts := map[string]int{}
	for _, result := range results {
		resultCounts[result.Result]++
	}
	if resultCounts["created"] != 1 || resultCounts["updated"] != 1 {
		t.Fatalf("unexpected concurrent results: %#v", results)
	}
	var revisionCount int64
	if err := db.Model(&models.DailyReviewReportRevision{}).Count(&revisionCount).Error; err != nil {
		t.Fatalf("count revisions: %v", err)
	}
	if revisionCount != 1 {
		t.Fatalf("revision count=%d, want 1", revisionCount)
	}
	var current models.DailyReviewReport
	if err := db.First(&current).Error; err != nil {
		t.Fatalf("load current report: %v", err)
	}
	var revision models.DailyReviewReportRevision
	if err := db.First(&revision).Error; err != nil {
		t.Fatalf("load revision: %v", err)
	}
	seen := map[string]bool{
		strings.TrimSpace(current.Markdown):  true,
		strings.TrimSpace(revision.Markdown): true,
	}
	for _, content := range contents {
		if !seen[content] {
			t.Fatalf("content %q missing from current/revision: current=%q revision=%q", content, current.Markdown, revision.Markdown)
		}
	}
}

func TestDailyReviewSaveTruncatesLongTitleByRunes(t *testing.T) {
	setupDailyReviewServiceTestDB(t)
	reportDate := mustDailyReviewDate(t, "2026-10-28")
	longTitle := strings.Repeat("港", maxDailyReviewTitleRunes+5)
	if _, err := DailyReviewService.Save(reportDate, "focus", "# "+longTitle+"\n\n内容"); err != nil {
		t.Fatalf("save long title: %v", err)
	}
	report, err := DailyReviewService.Get(reportDate, "focus")
	if err != nil {
		t.Fatalf("get report: %v", err)
	}
	if got := len([]rune(report.Title)); got != maxDailyReviewTitleRunes {
		t.Fatalf("title rune count=%d, want %d", got, maxDailyReviewTitleRunes)
	}
}

func TestDailyReviewGetPropagatesDatabaseErrors(t *testing.T) {
	db := setupDailyReviewServiceTestDB(t)
	if err := db.Migrator().DropTable(&models.DailyReviewReport{}); err != nil {
		t.Fatalf("drop reports table: %v", err)
	}
	if _, err := DailyReviewService.Get(mustDailyReviewDate(t, "2026-10-28"), "focus"); err == nil {
		t.Fatal("expected database error")
	}
}

func TestDailyReviewDashboardKeepsMissingSectionsPending(t *testing.T) {
	setupDailyReviewServiceTestDB(t)
	reportDate := mustDailyReviewDate(t, "2026-10-28")
	if _, err := DailyReviewService.Save(reportDate, "focus", "# 重点公司\n\n【公司A】\n\n内容"); err != nil {
		t.Fatalf("save focus report: %v", err)
	}

	dashboard, err := DailyReviewService.Dashboard(reportDate)
	if err != nil {
		t.Fatalf("load dashboard: %v", err)
	}
	if len(dashboard.Sections) != len(DailyReviewService.Types()) {
		t.Fatalf("sections length = %d", len(dashboard.Sections))
	}
	for i, section := range dashboard.Sections {
		if section.Kind != DailyReviewService.Types()[i].Kind {
			t.Fatalf("section order mismatch at %d: %#v", i, section)
		}
		if section.Kind == "focus" {
			if section.Status != "ready" || len(section.Metrics) != 1 || section.Metrics[0].Value != "1" {
				t.Fatalf("unexpected focus section: %#v", section)
			}
		} else if section.Status != "pending" {
			t.Fatalf("missing section %q status = %q", section.Kind, section.Status)
		}
	}
}

func TestDailyReviewSummaryCountsParsedMarkdownTables(t *testing.T) {
	summary := buildDailyReviewSummary("announcements", `# 公告筛选

## 值得关注

| 公司 | 标题 |
| --- | --- |
| A | 一 |
| B | 二 |

## 其他符合口径

| 公司 | 标题 |
| --- | --- |
| C | 三 |
`)
	if len(summary.Metrics) != 2 || summary.Metrics[0].Value != "2" || summary.Metrics[1].Value != "1" {
		t.Fatalf("unexpected metrics: %#v", summary.Metrics)
	}
}

func TestProsusSummaryKeepsPendingValuesAndIgnoresOtherTables(t *testing.T) {
	content := `# Prosus 跟踪

## 核心指标

| 指标 | 数值 |
| --- | --- |
| 上周回购（USD） | 待披露 |
| NAV Discount | 待配对 |

## 最近公告

| 开始 | 结束 |
| --- | --- |
| A | B |
`
	summary := buildDailyReviewSummary("prosus", content)
	if summary.NoItems || len(summary.Metrics) != 2 || summary.Metrics[0].Value != "待披露" || summary.Metrics[1].Value != "待配对" {
		t.Fatalf("unexpected Prosus metrics: %#v", summary)
	}
	if len(buildDailyReviewSummary("prosus", strings.Replace(content, "NAV Discount", "其他", 1)).Metrics) != 0 {
		t.Fatal("nonstandard table should remain in the report body")
	}
}

func TestProsusReadsLatestDisclosedWeekFromExistingSnapshot(t *testing.T) {
	setupDailyReviewServiceTestDB(t)
	day := mustDailyReviewDate(t, "2026-12-28")
	content := `# Prosus 跟踪 · 2026-12-28

## 核心指标

| 指标 | 数值 |
| --- | --- |
| 上周回购（USD） | 待披露 |
| NAV Discount | 39.77% |

**PRX 回购**：2026-12-21 至 2026-12-27 的回购公告待披露。[查看公告](https://www.prosus.com/news-insights)

最近已披露（非上周）：2026-12-14 至 2026-12-18，[2026-12-22 公告](https://www.prosus.com/news-insights/2026/update-on-repurchase-programme-22-12-2026)，回购金额（USD）$170,556,132.00。

**折价率**：2026-12-28，[每股 NAV](https://www.prosus.com/) €56.80，[PRX 收盘价](https://live.euronext.com/) €34.21。`
	if _, err := DailyReviewService.Save(day, "prosus", content); err != nil {
		t.Fatal(err)
	}
	report, err := DailyReviewService.Get(day, "prosus")
	if err != nil || report == nil {
		t.Fatalf("load snapshot: %v", err)
	}
	dashboard, err := DailyReviewService.Dashboard(day)
	if err != nil {
		t.Fatal(err)
	}
	wantBuyback := DailyReviewMetric{
		Label: "最近已披露回购（USD）", Value: "$170,556,132.00",
		Period: "12月14日 至 12月18日", PendingPeriod: "12月21日–24日",
	}
	wantNAV := DailyReviewMetric{Label: "NAV Discount", Value: "39.77%", Period: "12月28日"}
	for _, metrics := range [][]DailyReviewMetric{
		DailyReviewSummaryForReport(report).Metrics,
		dashboard.Sections[len(dashboard.Sections)-1].Metrics,
	} {
		if len(metrics) != 2 || metrics[0] != wantBuyback || metrics[1] != wantNAV {
			t.Fatalf("wrong disclosure period or NAV date: %#v", metrics)
		}
	}
	if report.Markdown != content+"\n" || !strings.Contains(report.SummaryJson, "待披露") {
		t.Fatal("displaying an older disclosure must not rewrite the original snapshot")
	}
}

func TestProsusPeriodsRequireAnEligibleDisclosure(t *testing.T) {
	day := mustDailyReviewDate(t, "2027-01-05")
	const current = "**PRX 回购**：2026-12-28 至 2026-12-31，[2027-01-05 公告](https://example.org/notice)。"
	const prior = "最近已披露（非上周）：2026-12-21 至 2026-12-24，[2026-12-29 公告](https://example.org/notice)，回购金额（USD）$1,200.00。"
	for _, tc := range []struct{ name, value, body, want, period string }{
		{"disclosed", "$2,000.00", current, "$2,000.00", "2026年12月28日 至 2026年12月31日"},
		{"unverified USD", "待核实", current, "待核实", "2026年12月28日 至 2026年12月31日"},
		{"pending refresh", "待更新", prior, "$1,200.00", "2026年12月21日 至 2026年12月24日"},
		{"no release", "待披露", "**PRX 回购**：2026-12-28 至 2027-01-03 的回购公告待披露。", "待披露", ""},
		{"future release", "待披露", strings.Replace(prior, "2026-12-29", "2027-01-06", 1), "待披露", ""},
		{"invalid period", "待披露", strings.Replace(prior, "2026-12-21", "2026-12-25", 1), "待披露", ""},
	} {
		t.Run(tc.name, func(t *testing.T) {
			metrics := []DailyReviewMetric{{Label: "上周回购（USD）", Value: tc.value}, {Label: "NAV Discount", Value: "待配对"}}
			applyProsusPeriods(metrics, tc.body+"\n\n**折价率**：暂无同日数据。", day)
			if metrics[0].Value != tc.want || metrics[0].Period != tc.period || metrics[1].Period != "" {
				t.Fatalf("unexpected metrics: %#v", metrics)
			}
			wantLabel, wantPending := "上周回购（USD）", ""
			if tc.value == "待披露" || tc.value == "待更新" {
				wantPending = "2026年12月28日–31日"
				if tc.period != "" {
					wantLabel = "最近已披露回购（USD）"
				}
			}
			if metrics[0].Label != wantLabel || metrics[0].PendingPeriod != wantPending {
				t.Fatalf("incorrect buyback label or pending week: %#v", metrics[0])
			}
		})
	}
}

func TestProsusPendingPeriodUsesTrackerTradingDays(t *testing.T) {
	for _, tc := range []struct{ report, want string }{
		{"2026-06-08", "6月1日–5日"},
		{"2026-07-06", "6月29日–7月3日"},
		{"2026-04-12", "3月30日–4月2日"}, // Sunday review, Good Friday closure
		{"2026-04-13", "4月7日–10日"},   // Easter Monday closure
		{"2026-05-04", "4月27日–30日"},
		{"2026-12-28", "12月21日–24日"},
		{"2026-01-05", "2025年12月29日–2026年1月2日"},
	} {
		if got := prosusPendingPeriod(mustDailyReviewDate(t, tc.report)); got != tc.want {
			t.Errorf("%s: pending period %q, want %q", tc.report, got, tc.want)
		}
	}
}

func setupDailyReviewServiceTestDB(t *testing.T) *gorm.DB {
	t.Helper()
	dsn := fmt.Sprintf("file:daily_review_service_%d?mode=memory&cache=shared&_fk=1", time.Now().UnixNano())
	db, err := gorm.Open(sqlite.Open(dsn), &gorm.Config{
		NamingStrategy: schema.NamingStrategy{TablePrefix: "t_", SingularTable: true},
		Logger:         logger.Default.LogMode(logger.Silent),
	})
	if err != nil {
		t.Fatalf("open sqlite: %v", err)
	}
	sqlDB, err := db.DB()
	if err != nil {
		t.Fatalf("get sql db: %v", err)
	}
	sqlDB.SetMaxOpenConns(1)
	sqlDB.SetMaxIdleConns(1)
	t.Cleanup(func() { _ = sqlDB.Close() })
	sqls.SetDB(db)
	if err := db.AutoMigrate(&models.DailyReviewReport{}, &models.DailyReviewReportRevision{}); err != nil {
		t.Fatalf("migrate daily review models: %v", err)
	}
	return db
}

func mustDailyReviewDate(t *testing.T, value string) time.Time {
	t.Helper()
	parsed, err := time.Parse(time.DateOnly, value)
	if err != nil {
		t.Fatalf("parse date: %v", err)
	}
	return parsed
}

func saveDailyReviewsConcurrently(reportDate time.Time, kind string, contents []string) ([]DailyReviewSaveResult, []error) {
	results := make([]DailyReviewSaveResult, len(contents))
	errs := make([]error, len(contents))
	start := make(chan struct{})
	var wait sync.WaitGroup
	for index, content := range contents {
		wait.Add(1)
		go func(index int, content string) {
			defer wait.Done()
			<-start
			results[index], errs[index] = DailyReviewService.Save(reportDate, kind, content)
		}(index, content)
	}
	close(start)
	wait.Wait()
	return results, errs
}
