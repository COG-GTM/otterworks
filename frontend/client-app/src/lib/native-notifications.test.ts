import { Capacitor } from "@capacitor/core";
import { LocalNotifications } from "@capacitor/local-notifications";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { notifyUploadComplete, notifyUploadFailed } from "./native-notifications";

vi.mock("@capacitor/core", () => ({
  Capacitor: { getPlatform: vi.fn(), isNativePlatform: vi.fn() },
}));

vi.mock("@capacitor/local-notifications", () => ({
  LocalNotifications: { checkPermissions: vi.fn(), schedule: vi.fn() },
}));

describe("native upload notifications", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(Capacitor.isNativePlatform).mockReturnValue(true);
    vi.mocked(LocalNotifications.checkPermissions).mockResolvedValue({ display: "granted" });
  });

  it("omits filenames from iOS notification previews", async () => {
    vi.mocked(Capacitor.getPlatform).mockReturnValue("ios");

    await notifyUploadComplete("private.txt");
    await notifyUploadFailed("private.txt");

    expect(LocalNotifications.schedule).toHaveBeenNthCalledWith(1, {
      notifications: [expect.objectContaining({
        title: "Upload complete",
        body: "A file finished uploading.",
      })],
    });
    expect(LocalNotifications.schedule).toHaveBeenNthCalledWith(2, {
      notifications: [expect.objectContaining({
        title: "Upload failed",
        body: "A file could not be uploaded.",
        channelId: "upload-errors",
      })],
    });
  });

  it("does not request exact alarms for immediate Android notices", async () => {
    vi.mocked(Capacitor.getPlatform).mockReturnValue("android");

    await notifyUploadComplete("report.txt");

    expect(LocalNotifications.schedule).toHaveBeenCalledWith({
      notifications: [expect.objectContaining({
        body: "report.txt finished uploading.",
        isExactNotification: false,
      })],
    });
  });
});
