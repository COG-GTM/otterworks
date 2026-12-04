import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";
import LoginPage from "@/pages/login";
import RegisterPage from "@/pages/register";

function renderWithRouter(ui: React.ReactElement) {
  return render(<MemoryRouter>{ui}</MemoryRouter>);
}

function pressKey(input: HTMLElement, capsLock: boolean, key = "a") {
  fireEvent.keyDown(input, { key, modifierCapsLock: capsLock });
  fireEvent.keyUp(input, { key, modifierCapsLock: capsLock });
}

describe("Caps Lock warning", () => {
  describe("Sign in page", () => {
    it("shows the warning while Caps Lock is on and hides it when turned off", () => {
      renderWithRouter(<LoginPage />);
      const password = screen.getByLabelText("Password");
      password.focus();

      expect(screen.queryByText("Caps Lock is on")).not.toBeInTheDocument();

      pressKey(password, true);
      expect(screen.getByText("Caps Lock is on")).toBeInTheDocument();
      expect(password).toHaveAttribute("aria-describedby", "password-caps-lock");

      pressKey(password, false, "CapsLock");
      expect(screen.queryByText("Caps Lock is on")).not.toBeInTheDocument();
      expect(password).not.toHaveAttribute("aria-describedby");
    });

    it("hides the warning when the password field loses focus", () => {
      renderWithRouter(<LoginPage />);
      const password = screen.getByLabelText("Password");

      pressKey(password, true);
      expect(screen.getByText("Caps Lock is on")).toBeInTheDocument();

      fireEvent.blur(password);
      expect(screen.queryByText("Caps Lock is on")).not.toBeInTheDocument();
    });

    it("does not warn when typing in the email field with Caps Lock on", () => {
      renderWithRouter(<LoginPage />);
      pressKey(screen.getByLabelText("Email"), true);
      expect(screen.queryByText("Caps Lock is on")).not.toBeInTheDocument();
    });
  });

  describe("Caps Lock key events", () => {
    it("hides the warning when Caps Lock is turned off even if the key reports a stale state", () => {
      renderWithRouter(<LoginPage />);
      const password = screen.getByLabelText("Password");

      pressKey(password, true);
      expect(screen.getByText("Caps Lock is on")).toBeInTheDocument();

      // Chrome on Linux reports the pre-toggle state on the Caps Lock key events.
      pressKey(password, true, "CapsLock");
      expect(screen.queryByText("Caps Lock is on")).not.toBeInTheDocument();

      pressKey(password, false, "CapsLock");
      expect(screen.getByText("Caps Lock is on")).toBeInTheDocument();
    });

    it("hides the warning when turning Caps Lock off sends only keyup (macOS)", () => {
      renderWithRouter(<LoginPage />);
      const password = screen.getByLabelText("Password");

      pressKey(password, true);
      fireEvent.keyUp(password, { key: "CapsLock", modifierCapsLock: false });
      expect(screen.queryByText("Caps Lock is on")).not.toBeInTheDocument();
    });

    it("keeps the warning in a live region that is always mounted", () => {
      renderWithRouter(<LoginPage />);
      const password = screen.getByLabelText("Password");
      const region = screen.getByRole("status");
      expect(region).toBeEmptyDOMElement();

      pressKey(password, true);
      expect(region).toHaveTextContent("Caps Lock is on");
    });
  });

  describe("Sign up page", () => {
    it("shows the warning under the password field only", () => {
      renderWithRouter(<RegisterPage />);
      const password = screen.getByLabelText("Password");

      pressKey(password, true);
      const warnings = screen.getAllByText("Caps Lock is on");
      expect(warnings).toHaveLength(1);
      expect(warnings[0].closest("p")).toHaveAttribute("id", "password-caps-lock");

      pressKey(password, false);
      expect(screen.queryByText("Caps Lock is on")).not.toBeInTheDocument();

      pressKey(password, true);
      fireEvent.blur(password);
      expect(screen.queryByText("Caps Lock is on")).not.toBeInTheDocument();
    });

    it("shows the warning under the confirm password field", () => {
      renderWithRouter(<RegisterPage />);
      const confirm = screen.getByLabelText("Confirm password");

      pressKey(confirm, true);
      expect(screen.getByText("Caps Lock is on").closest("p")).toHaveAttribute(
        "id",
        "confirmPassword-caps-lock"
      );

      fireEvent.blur(confirm);
      expect(screen.queryByText("Caps Lock is on")).not.toBeInTheDocument();
    });
  });
});
