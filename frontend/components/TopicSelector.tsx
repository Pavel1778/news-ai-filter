import { useState } from "react";

export default function TopicSelector({
  topics,
  onComplete,
}: {
  topics: string[];
  onComplete: (topics: string[]) => void;
}) {
  const [selected, setSelected] = useState<string[]>([]);

  function toggle(topic: string) {
    setSelected((items) => items.includes(topic) ? items.filter((item) => item !== topic) : [...items, topic]);
  }

  return (
    <>
      <div className="topics">
        {topics.map((topic) => (
          <button key={topic} className={selected.includes(topic) ? "active" : ""} onClick={() => toggle(topic)}>
            {topic}
          </button>
        ))}
      </div>
      <button className="button" onClick={() => onComplete(selected)}>Показать ленту</button>
    </>
  );
}
