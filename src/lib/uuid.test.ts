import { afterEach, describe, expect, it, vi } from "vitest";
import { randomUuid } from "./uuid";

describe("randomUuid", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("makes a version 4 UUID with random bytes when randomUUID is absent", () => {
    const getRandomValues = vi.fn((bytes: Uint8Array) => bytes.fill(0xff));
    vi.stubGlobal("crypto", { getRandomValues });

    expect(randomUuid()).toBe("ffffffff-ffff-4fff-bfff-ffffffffffff");
    expect(getRandomValues).toHaveBeenCalledOnce();
    expect(getRandomValues.mock.calls[0]?.[0]).toHaveLength(16);
  });

  it("uses the native UUID method when available", () => {
    const id = "00000000-0000-4000-8000-000000000000";
    const randomUUID = vi.fn(() => id);
    vi.stubGlobal("crypto", { randomUUID });

    expect(randomUuid()).toBe(id);
    expect(randomUUID).toHaveBeenCalledOnce();
  });
});
