import { expect, test, type Page } from "@playwright/test";

const card = "unifi-insights-topology-card";
const LONG = "USWFlexMiniLoungeDeskTV";

interface Box {
  name: string;
  top: number;
  right: number;
  bottom: number;
  left: number;
}

// Every device carries the long name, so every label has a neighbour to hit.
async function loadLongNames(
  page: Page,
  width: number,
  config: Record<string, string> = {},
): Promise<void> {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.route("**/test/fixtures/site-topology.json", async (route) => {
    const response = await route.fetch();
    const snapshot = (await response.json()) as {
      nodes: { id: string; name: string; state: string }[];
    };
    for (const node of snapshot.nodes) {
      if (!node.id.startsWith("dev:")) continue;
      node.name = LONG;
      if (node.id === "dev:uuid-flex" || node.id === "dev:uuid-pdu")
        node.state = "offline";
    }
    await route.fulfill({ response, json: snapshot });
  });
  // The frame is the page less the fixture's 12px body padding on each side.
  await page.goto(
    `/test/browser/fixture.html?width=${width - 24}&height=${Math.min(width, 800)}`,
  );
  await page.waitForFunction(() => window.fixtureReady === true);
  await page.evaluate((extra) => {
    const fixture = window as unknown as {
      fixtureCard: { setConfig(value: Record<string, string>): void };
    };
    fixture.fixtureCard.setConfig({
      type: "custom:unifi-insights-topology-card",
      entry_id: "entry-1",
      site_id: "site-1",
      ...extra,
    });
  }, config);
}

// A 12px text box is a little taller than the 14px line pitch.
const SLACK = 2;
const overlaps = (a: Box, b: Box): boolean =>
  a.left < b.right &&
  b.left < a.right &&
  a.top < b.bottom - SLACK &&
  b.top < a.bottom - SLACK;

const boxes = (page: Page, selector: string): Promise<Box[]> =>
  page.locator(`${card} uit-graph-view ${selector}`).evaluateAll((elements) =>
    elements.map((element) => {
      const { top, right, bottom, left } = element.getBoundingClientRect();
      const node = element.closest("g.node")?.getAttribute("data-id");
      return {
        name: `${node ?? ""} ${element.textContent}`,
        top,
        right,
        bottom,
        left,
      };
    }),
  );

const graphs: [number, Record<string, string>][] = [
  [1280, {}],
  [1536, {}],
  [1920, {}],
  [1280, { density: "compact" }],
  [1280, { layout: "tiered" }],
];

for (const [width, config] of graphs) {
  test(`graph shows long names whole at ${width}px ${JSON.stringify(config)}`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 900 });
    await loadLongNames(page, width, config);
    const labels = page.locator(
      `${card} uit-graph-view g.nodes g.node[data-id^="dev:"] text.label`,
    );
    await expect(labels).toHaveCount(8);
    for (const label of await labels.all())
      await expect(label).toHaveText(LONG);

    const text = await boxes(
      page,
      "g.nodes text.label, g.nodes text.state-text",
    );
    const other = [
      ...(await boxes(page, "g.nodes circle.disc")),
      ...(await boxes(page, "text.link-label")),
    ];
    const hits = text.flatMap((a, i) =>
      [...text.slice(i + 1), ...other]
        .filter((b) => overlaps(a, b))
        .map((b) => `${a.name} / ${b.name}`),
    );
    expect(hits).toEqual([]);
  });
}

test("list shows long names whole at 390px", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await loadLongNames(page, 390, { view: "list" });
  const names = page
    .locator(`${card} uit-list-view .name`)
    .filter({ hasText: LONG });
  await expect(names).toHaveCount(8);
  const rows = await names.evaluateAll((elements) =>
    elements.map((element) => {
      const row = element.parentElement!;
      const range = document.createRange();
      range.selectNodeContents(element);
      const tops = [...range.getClientRects()].map((r) => Math.round(r.top));
      return {
        cut:
          element.scrollWidth > element.clientWidth ||
          row.scrollWidth > row.clientWidth,
        lines: new Set(tops).size,
      };
    }),
  );
  // Two lines; the deepest row with a state text may need a third, by font.
  expect(rows.filter((row) => row.cut || row.lines > 3)).toEqual([]);

  // A wrapping name must not squeeze the chevron and shift its row.
  const widths = await page
    .locator(`${card} uit-list-view .chevron`)
    .evaluateAll((elements) =>
      elements.map((element) => element.getBoundingClientRect().width),
    );
  expect(new Set(widths)).toEqual(new Set([24]));
});
