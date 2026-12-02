import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Trans } from "react-i18next";
import { describe, expect, it, vi } from "vitest";

import { docsLanguage, docsStrings } from "@/apidocs/page";
import { LanguageSwitcher } from "@/components/layout/LanguageSwitcher";
import { initI18n } from "@/i18n";

describe("Simplified Chinese overlay", () => {
  it("detects zh-CN and preserves manual preferences across language detection", async () => {
    const browser = vi.spyOn(window.navigator, "languages", "get").mockReturnValue(["zh-CN"]);
    const primary = vi.spyOn(window.navigator, "language", "get").mockReturnValue("zh-CN");
    localStorage.removeItem("rdpanel-lang");
    const i18n = initI18n();
    try {
      expect(i18n.resolvedLanguage).toBe("zh");
      expect(document.documentElement.lang).toMatch(/^zh(?:-|$)/i);
      expect(i18n.t("login.title")).toBe("登录");
      expect(i18n.t("table.selected", { count: 1 })).toBe("已选择 1 项");
      expect(i18n.t("table.selected", { count: 5 })).toBe("已选择 5 项");

      const user = userEvent.setup();
      render(<LanguageSwitcher />);
      for (const [label, choice, lang, heading] of [
        ["语言", "English", "en", "Dashboard"],
        ["Language", "Русский", "ru", "Сводка"],
        ["Язык", "简体中文", "zh", "仪表板"],
      ]) {
        await user.click(screen.getByRole("button", { name: label }));
        await user.click(screen.getByRole("menuitemradio", { name: choice }));
        expect(localStorage.getItem("rdpanel-lang")).toBe(lang);
        await act(async () => { await i18n.changeLanguage(); }); // Detect again, as on the next visit.
        expect(i18n.resolvedLanguage).toBe(lang);
        expect(i18n.t("nav.dashboard")).toBe(heading);
        expect(document.documentElement.lang).toBe(lang);
      }

      i18n.addResource("en", "translation", "overlayFuture.notTranslated", "New release label");
      expect(i18n.getResource("zh", "translation", "overlayFuture.notTranslated")).toBeUndefined();
      render(<Trans parent="span" i18nKey="overlayFuture.notTranslated" />);
      expect(screen.getByText("New release label")).toBeVisible();
    } finally {
      browser.mockRestore();
      primary.mockRestore();
      localStorage.removeItem("rdpanel-lang");
    }
  });

  it("uses the same stored language or browser language for the API docs page", () => {
    expect(docsStrings(docsLanguage(null, "zh-CN")).title).toBe("API 文档");
    expect(docsStrings(docsLanguage("zh", "en-US")).back).toBe("返回面板");
    expect(docsLanguage("ru", "zh-CN")).toBe("ru");
    expect(docsLanguage("en", "zh-CN")).toBe("en");
  });
});
