package migrations

import (
	"strings"
	"testing"
)

func TestTruthNavigation(t *testing.T) {
	for _, s := range []string{`[{"url":"/kalshi"},{"url":"/end"}]`, `[{"url":"/parent","children":[{"url":"/truth"}]}]`} {
		for i := 0; i < 2; i++ {
			out, _, err := insertSiteNav(s, "Truth Social", "/truth", "/kalshi")
			if err != nil || strings.Count(out, "/truth") != 1 || (strings.Contains(out, "/end") && strings.Index(out, "/truth") > strings.Index(out, "/end")) {
				t.Fatal(out, err)
			}
			s = out
		}
	}
}
