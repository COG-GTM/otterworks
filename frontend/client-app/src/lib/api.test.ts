import { describe, it, expect, vi, beforeEach } from "vitest";

vi.mock("./api-client", () => ({
  apiClient: {
    get: vi.fn(),
    post: vi.fn(),
    put: vi.fn(),
    patch: vi.fn(),
    delete: vi.fn(),
  },
}));

import { apiClient } from "./api-client";
import { authApi } from "./api";

const mockedClient = vi.mocked(apiClient);

describe("authApi.updateProfile", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("sends PUT /auth/profile, the verb auth-service maps, and returns the updated user", async () => {
    const updatedUser = { id: "u1", email: "otter@example.com", displayName: "Otter" };
    mockedClient.put.mockResolvedValueOnce({ data: updatedUser });

    const updates = { displayName: "Otter", avatarUrl: "https://example.com/a.png" };
    const result = await authApi.updateProfile(updates);

    expect(mockedClient.put).toHaveBeenCalledWith("/auth/profile", updates);
    expect(mockedClient.patch).not.toHaveBeenCalled();
    expect(result).toEqual(updatedUser);
  });
});
