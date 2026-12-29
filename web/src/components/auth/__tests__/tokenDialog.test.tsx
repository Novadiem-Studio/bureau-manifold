import { act, fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";
import { installFakeApi } from "../../../../tests/fakeApi";
import { listProjects } from "../../../lib/api/endpoints";
import { tokenStore } from "../../../lib/auth/token";
import { TokenDialog } from "../TokenDialog";

beforeEach(() => {
  tokenStore.clear();
});

describe("TokenDialog", () => {
  it("stays closed with no 401, and requests carry no bearer (open mode)", async () => {
    const api = installFakeApi([{ method: "GET", path: "/v1/projects", response: { body: { projects: [] } } }]);
    render(<TokenDialog />);

    await act(() => listProjects());

    expect(screen.queryByRole("dialog")).toBeNull();
    expect(api.requestLog[0]?.headers).not.toHaveProperty("authorization");
  });

  it("opens after a 401 and sends the saved token on the next request", async () => {
    let calls = 0;
    const api = installFakeApi([
      {
        method: "GET",
        path: "/v1/projects",
        handler: () => {
          calls += 1;
          return calls === 1
            ? { status: 401, body: { error: "unauthorized" } }
            : { body: { projects: [] } };
        },
      },
    ]);
    render(<TokenDialog />);
    expect(screen.queryByRole("dialog")).toBeNull();

    await act(async () => {
      await expect(listProjects()).rejects.toMatchObject({ status: 401 });
    });

    expect(screen.getByRole("dialog")).toBeTruthy();
    const input = screen.getByLabelText("Bearer token");
    expect(input.getAttribute("type")).toBe("password");
    expect(input.getAttribute("autocomplete")).toBe("off");

    fireEvent.change(input, { target: { value: "test-bearer-token" } });
    fireEvent.click(screen.getByRole("button", { name: "Save token" }));
    expect(screen.queryByRole("dialog")).toBeNull();

    await act(() => listProjects());
    expect(api.requestLog[1]?.headers.authorization).toBe("Bearer test-bearer-token");
  });
});
