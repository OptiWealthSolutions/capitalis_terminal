import SharePreviewClient from "./SharePreviewClient";

export function generateStaticParams() {
  return [
    { id: "performance" },
    { id: "conviction" },
    { id: "preview" },
  ];
}

export default function SharePreviewPage() {
  return <SharePreviewClient />;
}
