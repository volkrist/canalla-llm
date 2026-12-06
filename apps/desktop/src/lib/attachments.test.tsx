import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import Composer from "../components/Composer";

function render(attachments: string[]) {
  return renderToStaticMarkup(
    <Composer
      busy={false}
      streaming={false}
      connected
      onSend={async () => true}
      onStop={() => {}}
      draft="вопрос"
      setDraft={() => {}}
      attachments={attachments}
      onRemoveAttachment={() => {}}
      onAttachmentsSent={() => {}}
    />,
  );
}

describe("composer attachments", () => {
  it("shows exactly the files that were attached", () => {
    const html = render(["aurora.txt", "notes.pdf"]);
    expect(html).toContain("Прикреплено к следующему сообщению");
    expect(html).toContain("aurora.txt");
    expect(html).toContain("notes.pdf");
    expect(html).toContain("Убрать вложение aurora.txt");
    expect(html).toContain("Убрать вложение notes.pdf");
  });

  it("renders no attachment block when nothing is attached", () => {
    const html = render([]);
    expect(html).not.toContain("composer-attachments");
    expect(html).not.toContain("Прикреплено к следующему сообщению");
  });
});
