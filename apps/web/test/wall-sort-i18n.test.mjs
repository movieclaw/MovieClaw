import assert from "node:assert/strict";
import test from "node:test";
import { homeSortPresets } from "../lib/home-rows.ts";
import { sortDirections, sortPrefLabels, SORT_NATURAL_ASC } from "../lib/wall-sort.ts";

test("wall sorting localizes display labels while preserving natural order", () => {
  for (const locale of ["en", "zh-Hans", "en"]) {
    const values = sortDirections(locale);
    for (const key of Object.keys(values)) assert.equal(values[key].naturalAsc, SORT_NATURAL_ASC[key]);
    for (const key of ["added_at", "release_date", "last_played", "rating"]) {
      assert.equal(values[key].asc, homeSortPresets(locale)[key].direction.asc);
      assert.equal(values[key].desc, homeSortPresets(locale)[key].direction.desc);
    }
    if (locale === "en") {
      assert.equal(values.runtime.asc, "Short → long");
      assert.equal(values.rating.desc, "High → low");
      assert.equal(sortPrefLabels(locale).title, "By title");
      assert.doesNotMatch(JSON.stringify(values), /[\u3400-\u9fff]/u);
    }
  }
});
