package services

import "time"

// Stored tracker reports describe a Monday–Sunday week. Only the pending
// notice needs its trading days; a released period always comes from the issuer.
func prosusPendingPeriod(reportDate time.Time) string {
	daysSinceMonday := (int(reportDate.Weekday()) + 6) % 7
	monday := reportDate.AddDate(0, 0, -7-daysSinceMonday)
	var first, last time.Time
	for i := 0; i < 5; i++ {
		day := monday.AddDate(0, 0, i)
		if prosusMarketHoliday(day) {
			continue
		}
		if first.IsZero() {
			first = day
		}
		last = day
	}
	startLayout, endLayout := "1月2日", "2日"
	if first.Year() != reportDate.Year() {
		startLayout = "2006年1月2日"
	}
	if first.Year() != last.Year() {
		endLayout = "2006年1月2日"
	} else if first.Month() != last.Month() {
		endLayout = "1月2日"
	}
	return first.Format(startLayout) + "–" + last.Format(endLayout)
}

// Mirrors scripts/prosus_tracker/sources.py:trading_days for XAMS, including
// shortened sessions and the closures on Good Friday and Easter Monday.
func prosusMarketHoliday(day time.Time) bool {
	switch day.Format("01-02") {
	case "01-01", "05-01", "12-25", "12-26":
		return true
	}
	if day.Month() != time.March && day.Month() != time.April {
		return false
	}
	// Gregorian Easter Sunday (Meeus/Jones/Butcher), as in the tracker.
	year := day.Year()
	a, b, c := year%19, year/100, year%100
	f := (b + 8) / 25
	g := (b - f + 1) / 3
	h := (19*a + b - b/4 - g + 15) % 30
	l := (32 + 2*(b%4) + 2*(c/4) - h - c%4) % 7
	m := (a + 11*h + 22*l) / 451
	n := h + l - 7*m + 114
	easter := time.Date(year, time.Month(n/31), n%31+1, 0, 0, 0, 0, day.Location())
	delta := day.YearDay() - easter.YearDay()
	return delta == -2 || delta == 1
}
