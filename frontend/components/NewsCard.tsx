import { assetUrl } from "../lib/api";

export default function NewsCard({ item }: { item: any }) {
  const image = assetUrl(item.selected_media?.public_url || item.image_url);

  return (
    <article className="card">
      {image ? <img src={image} alt="" /> : <div className="imageFallback">{item.topic}</div>}
      <h2>{item.title}</h2>
      <p>{item.summary}</p>
      <div className="meta">
        <span>{item.source?.title}</span>
        <span>{new Date(item.published_at).toLocaleString("ru-RU")}</span>
        <span>{item.topic}</span>
        <span>важность {Math.round(item.importance_score || 0)}</span>
      </div>
      <p className="reason">{item.why_in_feed}</p>
      <div className="actions">
        <button>Сохранить</button>
        <button>Скрыть</button>
        <button>Меньше такого</button>
        <button>Больше такого</button>
      </div>
    </article>
  );
}
