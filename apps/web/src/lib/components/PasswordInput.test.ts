// @vitest-environment jsdom

import { cleanup, fireEvent, render, screen } from "@testing-library/svelte";
import { afterEach, describe, expect, it } from "vitest";

import PasswordInput from "./PasswordInput.svelte";

afterEach(() => cleanup());

describe("PasswordInput", () => {
  it("reveals and hides one password without changing its value", async () => {
    render(PasswordInput, {
      props: {
        value: "correct horse battery staple",
        inputId: "account-password",
        label: "Account password",
        autocomplete: "current-password",
        required: true,
      },
    });

    const input = screen.getByLabelText("Account password") as HTMLInputElement;
    expect(input.type).toBe("password");
    expect(input.value).toBe("correct horse battery staple");

    await fireEvent.click(
      screen.getByRole("button", { name: "Show Account password" }),
    );
    expect(input.type).toBe("text");
    expect(input.value).toBe("correct horse battery staple");

    await fireEvent.click(
      screen.getByRole("button", { name: "Hide Account password" }),
    );
    expect(input.type).toBe("password");
  });
  it("updates readonly props and the bound value, and disables reveal with its input", async () => {
    const view = render(PasswordInput, {
      value: "typed password",
      inputId: "pw",
      label: "Password",
      disabled: false,
    });
    const input = screen.getByLabelText("Password");
    await fireEvent.input(input, { target: { value: "changed password" } });
    await view.rerender({
      value: "changed password",
      inputId: "pw",
      label: "Updated password",
      disabled: true,
    });
    expect(screen.getByLabelText("Updated password")).toHaveProperty(
      "value",
      "changed password",
    );
    expect(input).toHaveProperty("disabled", true);
    expect(
      screen.getByRole("button", { name: "Show Updated password" }),
    ).toHaveProperty("disabled", true);
  });
});
