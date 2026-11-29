import { buildHealthPayload } from "./server";

test("buildHealthPayload returns healthy status", () => {
  expect(buildHealthPayload("web").healthy).toBe(true);
});
