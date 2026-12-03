import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import { authApi } from "./api";
import { billingServer } from "../test-setup";

describe("authApi.updateProfile", () => {
  it("saves the profile with PUT /auth/profile, the only update verb auth-service maps", async () => {
    let received: unknown;
    billingServer.use(
      http.put("*/api/v1/auth/profile", async ({ request }) => {
        received = await request.json();
        return HttpResponse.json({
          id: "user-1",
          email: "otter@example.com",
          display_name: "Renamed Otter",
        });
      }),
      http.all("*/api/v1/auth/profile", () => new HttpResponse(null, { status: 500 })),
    );

    const updated = await authApi.updateProfile({ displayName: "Renamed Otter" });

    expect(received).toEqual({ displayName: "Renamed Otter" });
    expect(updated).toEqual({
      id: "user-1",
      email: "otter@example.com",
      displayName: "Renamed Otter",
    });
  });
});
