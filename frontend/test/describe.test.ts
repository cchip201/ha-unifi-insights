import { expect, it } from "vitest";
import { makeLocalize } from "../src/localize";
import {
  describeVisual,
  formatSpeed,
  formatSpeedLong,
  linkLabel,
  labelLines,
  nameParts,
  truncate,
  visualStateKey,
  visualTitle,
} from "../src/views/describe";
import { fixtureModel, fixtureSnapshot } from "./helpers";

const localize = makeLocalize("en");

it("formats link speeds", () => {
  expect([formatSpeed(10000), formatSpeed(2500), formatSpeed(100)]).toEqual([
    "10G",
    "2.5G",
    "100M",
  ]);
  expect([formatSpeedLong(10000), formatSpeedLong(100)]).toEqual([
    "10 gigabit",
    "100 megabit",
  ]);
});

it("labels links with port, speed and PoE", () => {
  expect(
    linkLabel({
      source: "a",
      target: "b",
      medium: "wired",
      parent_port: 20,
      speed_mbps: 2500,
      poe_power_w: 12.3,
    }),
  ).toBe("p20 · 2.5G · PoE");
  expect(linkLabel(undefined)).toBe("");
});

it("truncates by characters with an ellipsis", () => {
  expect(truncate("short", 22)).toBe("short");
  expect(truncate("a".repeat(30), 22)).toBe(`${"a".repeat(21)}…`);
});

it("splits names where a new word starts", () => {
  expect(nameParts("USWFlexMiniLoungeDeskTV")).toEqual([
    "USW",
    "Flex",
    "Mini",
    "Lounge",
    "Desk",
    "TV",
  ]);
  expect(nameParts("U6Enterprise spare-unit_2")).toEqual([
    "U6",
    "Enterprise ",
    "spare-",
    "unit_",
    "2",
  ]);
});

it.each([
  ["Core 24", 18, ["Core 24"]],
  ["USWFlexMiniLoungeDeskTV", 18, ["USWFlexMini", "LoungeDeskTV"]],
  ["USWFlexMiniLoungeDeskTV", 13, ["USWFlexMini", "LoungeDeskTV"]],
  // A space wins over a more even cut inside a word.
  ["Rack USWFlexMini", 13, ["Rack", "USWFlexMini"]],
  // No whole cut fits: fill the first line, shorten the second.
  ["Lounge Desk Television Cabinet", 13, ["Lounge Desk", "Television C…"]],
  ["x".repeat(30), 13, ["x".repeat(13), `${"x".repeat(12)}…`]],
])("wraps %s at %i characters a line", (name, max, lines) => {
  expect(labelLines(name, max)).toEqual(lines);
});

it("describes nodes and groups for screen readers", () => {
  const model = fixtureModel();
  expect(
    describeVisual(model, model.visuals.get("dev:uuid-core")!, localize),
  ).toBe("Switch Core 24, online, uplink port 11 at 10 gigabit");
  expect(
    describeVisual(model, model.visuals.get("dev:uuid-u1")!, localize),
  ).toBe("Switch Ultra A, online, 1 client, uplink port 6 at 1 gigabit");
  expect(
    describeVisual(model, model.visuals.get("group:dev:uuid-ap")!, localize),
  ).toBe("1 client: 1 wireless, 0 offline");
  expect(visualTitle(model.visuals.get("group:dev:uuid-ap")!, localize)).toBe(
    "1 client",
  );
});

it("says an offline optional device is optional", () => {
  const model = fixtureModel();
  const flex = model.visuals.get("dev:uuid-flex")!;
  expect(describeVisual(model, flex, localize)).toContain(
    ", offline (optional), ",
  );
  expect(visualStateKey(flex)).toBe("state.offline_optional");
});

it.each(["online", "unknown"] as const)(
  "keeps the plain %s wording for an optional device",
  (state) => {
    const snapshot = fixtureSnapshot();
    snapshot.nodes.find((n) => n.id === "dev:uuid-flex")!.state = state;
    const model = fixtureModel({}, snapshot);
    expect(visualStateKey(model.visuals.get("dev:uuid-flex")!)).toBe(
      `state.${state}`,
    );
  },
);

it("describes a WAN as a connection of its gateway", () => {
  const model = fixtureModel();
  expect(
    describeVisual(model, model.visuals.get("wan:uuid-gw:wan2")!, localize),
  ).toBe("WAN 5G Backup, disconnected, internet connection of Gateway");
  expect(visualStateKey(model.visuals.get("wan:uuid-gw:wan")!)).toBe(
    "state.connected",
  );
  expect(visualStateKey(model.visuals.get("group:dev:uuid-ap")!)).toBe(
    "state.online",
  );
});
