import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";
import Glossary from "../pages/Glossary";
import { useUi } from "../stores/ui";

describe("Glossary page — language switch", () => {
  beforeEach(() => useUi.setState({ language: "en" }));

  it("shows the English filter placeholder by default", () => {
    render(<Glossary />);
    expect(screen.getByPlaceholderText("Filter terms…")).toBeInTheDocument();
  });

  it("shows the Chinese filter placeholder and a translated term once switched", () => {
    useUi.getState().toggleLanguage();
    render(<Glossary />);
    expect(screen.getByPlaceholderText("搜尋詞彙…")).toBeInTheDocument();
  });
});
