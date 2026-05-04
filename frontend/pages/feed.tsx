import { useEffect, useState } from "react";
import Header from "../components/Header";
import Loader from "../components/Loader";
import NewsCard from "../components/NewsCard";
import { apiUrl } from "../lib/api";

export default function FeedPage() {
  const [items, setItems] = useState<any[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    fetch(apiUrl("/articles?period=24h&limit=50"))
      .then((response) => response.json())
      .then((payload) => setItems(payload.items || []))
      .finally(() => setLoading(false));
  }, []);

  return (
    <main className="screen">
      <Header title="PixelNews" />
      {loading ? <Loader /> : <section className="feed">{items.map((item) => <NewsCard key={item.id} item={item} />)}</section>}
    </main>
  );
}
