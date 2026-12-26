import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";

import { AIProvidersPanel } from "@/components/settings/AIProvidersPanel";
import { I18nProvider } from "@/design-system/i18n";
import { ThemeProvider } from "@/design-system/theme-provider";
import { SignalLoomApiClient } from "@/lib/api";
import { fakeClient } from "@/test/fake-server";

afterEach(() => {
  cleanup();
});

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function renderPanel(client: SignalLoomApiClient) {
  return render(
    <I18nProvider>
      <ThemeProvider>
        <AIProvidersPanel client={client} />
      </ThemeProvider>
    </I18nProvider>,
  );
}

function baseProviders(openaiConfigured = false) {
  return {
    default_model: openaiConfigured ? "openai/gpt-4o-mini" : null,
    providers: [
      {
        id: "codex",
        label: "Codex (ChatGPT OAuth)",
        auth_kind: "oauth_device",
        configured: false,
        configured_via: null,
        base_url: null,
        default_base_url: "https://chatgpt.com/backend-api/codex",
        token_path: null,
        default_token_path: "/Users/test/.codex/auth.json",
        account: null,
        models: [],
        models_error: null,
      },
      {
        id: "openai",
        label: "OpenAI",
        auth_kind: "api_key",
        configured: openaiConfigured,
        configured_via: openaiConfigured ? "stored" : null,
        base_url: null,
        default_base_url: "https://api.openai.com/v1",
        token_path: null,
        default_token_path: null,
        account: null,
        models: openaiConfigured
          ? [{ provider: "openai", model: "gpt-4o-mini", ref: "openai/gpt-4o-mini", label: "GPT-4o Mini" }]
          : [],
        models_error: null,
      },
      {
        id: "gemini",
        label: "Google Gemini",
        auth_kind: "api_key",
        configured: false,
        configured_via: null,
        base_url: null,
        default_base_url: "https://generativelanguage.googleapis.com/v1beta",
        token_path: null,
        default_token_path: null,
        account: null,
        models: [],
        models_error: null,
      },
      {
        id: "ollama",
        label: "Ollama (Local / Homelab)",
        auth_kind: "local_server",
        configured: false,
        configured_via: null,
        base_url: null,
        default_base_url: "http://127.0.0.1:11434",
        token_path: null,
        default_token_path: null,
        account: null,
        models: [],
        models_error: null,
      },
    ],
  };
}

describe("AIProvidersPanel pre-save connection test & Codex OAuth flow", () => {
  it("blocks API key registration until live connection test passes and invalidates on edit", async () => {
    const user = userEvent.setup();
    let openaiSaved = false;
    const savedBodies: unknown[] = [];

    const client = new SignalLoomApiClient("http://test", async (input, init) => {
      const url = String(input);
      if (url.includes("/ai/providers/codex/device")) {
        return jsonResponse({ signed_in: null, flow: null });
      }
      if (url.includes("/ai/providers/openai/test") && init?.method === "POST") {
        const body = JSON.parse(String(init.body ?? "{}")) as { api_key?: string };
        if (body.api_key === "sk-bad-key") {
          return jsonResponse({ code: "provider_auth", message: "Invalid API key", detail: null }, 401);
        }
        return jsonResponse({
          ok: true,
          provider: "openai",
          tested_model: "openai/gpt-4o-mini",
          model_count: 2,
          latency_ms: 142,
          models: [{ provider: "openai", model: "gpt-4o-mini", ref: "openai/gpt-4o-mini", label: "GPT-4o Mini" }],
        });
      }
      if (url.includes("/ai/providers/openai/credentials") && init?.method === "PUT") {
        openaiSaved = true;
        savedBodies.push(JSON.parse(String(init.body)));
        return jsonResponse(baseProviders(true).providers[1]);
      }
      if (url.includes("/ai/providers")) {
        return jsonResponse(baseProviders(openaiSaved));
      }
      return jsonResponse({});
    });

    renderPanel(client);
    await user.click(await screen.findByTestId("open-provider-openai"));
    const keyInput = await screen.findByTestId("input-apikey-openai");
    const testBtn = screen.getByTestId("test-provider-openai");
    const saveBtn = screen.getByTestId("save-provider-openai");

    expect(saveBtn).toBeDisabled();

    // 1. Typing a bad key enables Test, NOT Save
    await user.type(keyInput, "sk-bad-key");
    expect(testBtn).toBeEnabled();
    expect(saveBtn).toBeDisabled();
    await user.click(testBtn);
    expect(await screen.findByRole("alert")).toHaveTextContent("Invalid API key");
    expect(saveBtn).toBeDisabled();
    await user.click(saveBtn);
    expect(savedBodies).toHaveLength(0);

    // 2. Typing a good key & passing Test enables Save
    await user.clear(keyInput);
    await user.type(keyInput, "sk-good-key");
    await user.click(testBtn);
    expect(await screen.findByTestId("test-ok-openai")).toHaveTextContent("openai/gpt-4o-mini");
    expect(saveBtn).toBeEnabled();

    // 3. Editing the key after passing Test MUST re-disable Save until re-tested
    await user.type(keyInput, "x");
    expect(saveBtn).toBeDisabled();

    // 4. Re-test & register saves credentials and refreshes connected models
    await user.click(testBtn);
    expect(await screen.findByTestId("test-ok-openai")).toBeVisible();
    await user.click(saveBtn);
    await waitFor(() => expect(savedBodies).toHaveLength(1));
    expect(savedBodies[0]).toEqual({ api_key: "sk-good-keyx" });
    await waitFor(() => expect(screen.getByTestId("ai-default-model-select")).toHaveTextContent("OpenAI · GPT-4o Mini"));
  });

  it("asks for the key again before a stored one could go to a new address", async () => {
    const user = userEvent.setup();
    const { client, sent } = fakeClient((path) => path.startsWith("/ai/providers") ? baseProviders(true) : undefined);
    renderPanel(client);
    await user.click(await screen.findByTestId("open-provider-openai"));
    fireEvent.change(screen.getByTestId("input-baseurl-openai"), { target: { value: "https://other.example/v1" } });
    expect(screen.getByRole("note")).toHaveTextContent("키도 다시 넣어야 합니다");
    expect(screen.getByTestId("test-provider-openai")).toBeDisabled();
    expect(sent("/ai/providers/openai/test")).toHaveLength(0);
  });

  it("disconnects only after a confirmation", async () => {
    const user = userEvent.setup();
    const { client, calls } = fakeClient((path, init) => init?.method === "PUT" ? baseProviders(false).providers[1] : path.startsWith("/ai/providers") ? baseProviders(true) : undefined);
    const removals = () => calls.filter(({ method }) => method === "PUT").map(({ body }) => body);
    renderPanel(client);
    await user.click(await screen.findByTestId("open-provider-openai"));
    await user.click(screen.getByTestId("clear-provider-openai"));
    expect(removals()).toEqual([]);
    await user.click(await screen.findByTestId("confirm-dialog-confirm"));
    await waitFor(() => expect(removals()).toEqual([{ api_key: "" }]));
  });

  it("starts Codex OAuth device sign-in and shows user code + verification link", async () => {
    const user = userEvent.setup();
    const client = new SignalLoomApiClient("http://test", async (input, init) => {
      const url = String(input);
      if (url.endsWith("/ai/providers/codex/device/start") && init?.method === "POST") {
        return jsonResponse({
          state: "pending",
          verification_url: "https://auth.openai.com/codex/device",
          user_code: "ZXCV-9876",
          expires_at_utc: "2026-12-19T12:30:00Z",
          interval_seconds: 5,
        });
      }
      if (url.endsWith("/ai/providers/codex/device")) {
        return jsonResponse({ signed_in: null, flow: null });
      }
      if (url.includes("/ai/providers")) {
        return jsonResponse(baseProviders(false));
      }
      return jsonResponse({});
    });

    renderPanel(client);
    await user.click(await screen.findByTestId("open-provider-codex"));
    const signInBtn = await screen.findByTestId("codex-signin-btn");
    await user.click(signInBtn);
    expect(await screen.findByTestId("codex-user-code")).toHaveTextContent("ZXCV-9876");
    expect(screen.getByRole("link", { name: /인증 페이지 열기/ })).toHaveAttribute(
      "href",
      "https://auth.openai.com/codex/device",
    );
  });

  it("tests and registers a local Ollama server with URL only (no API key required)", async () => {
    const user = userEvent.setup();
    const savedBodies: unknown[] = [];

    const client = new SignalLoomApiClient("http://test", async (input, init) => {
      const url = String(input);
      if (url.includes("/ai/providers/codex/device")) {
        return jsonResponse({ signed_in: null, flow: null });
      }
      if (url.includes("/ai/providers/ollama/test") && init?.method === "POST") {
        return jsonResponse({
          ok: true,
          provider: "ollama",
          tested_model: "ollama/qwen3:32b",
          model_count: 1,
          latency_ms: 48,
          models: [{ provider: "ollama", model: "qwen3:32b", ref: "ollama/qwen3:32b", label: "qwen3:32b" }],
        });
      }
      if (url.includes("/ai/providers/ollama/credentials") && init?.method === "PUT") {
        savedBodies.push(JSON.parse(String(init.body)));
        return jsonResponse({
          ...baseProviders(false).providers[3],
          configured: true,
          configured_via: "stored",
          base_url: "http://192.168.1.50:11434",
          models: [{ provider: "ollama", model: "qwen3:32b", ref: "ollama/qwen3:32b", label: "qwen3:32b" }],
        });
      }
      if (url.includes("/ai/providers")) {
        return jsonResponse(baseProviders(false));
      }
      return jsonResponse({});
    });

    renderPanel(client);
    await user.click(await screen.findByTestId("open-provider-ollama"));
    const urlInput = await screen.findByTestId("input-baseurl-ollama");
    const testBtn = screen.getByTestId("test-provider-ollama");
    const saveBtn = screen.getByTestId("save-provider-ollama");

    // Save requires connection test first even for local server
    expect(saveBtn).toBeDisabled();
    fireEvent.change(urlInput, { target: { value: "http://192.168.1.50:11434" } });
    await user.click(testBtn);
    expect(await screen.findByTestId("test-ok-ollama")).toHaveTextContent("ollama/qwen3:32b");
    expect(saveBtn).toBeEnabled();

    await user.click(saveBtn);
    await waitFor(() => expect(savedBodies).toHaveLength(1));
    expect(savedBodies[0]).toEqual({ base_url: "http://192.168.1.50:11434" });
  });
});
