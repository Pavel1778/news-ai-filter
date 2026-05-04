import { useRouter } from "next/router";
import TopicSelector from "../components/TopicSelector";
import { apiUrl } from "../lib/api";

const topics = ["ИИ", "Бизнес", "Крипта", "Политика", "Наука", "Стартапы", "Технологии", "Игры"];

export default function OnboardingPage() {
  const router = useRouter();

  async function complete(interests: string[]) {
    await fetch(apiUrl("/onboarding/complete"), {
      method: "POST",
      headers: {"content-type": "application/json"},
      body: JSON.stringify({ interests })
    });
    window.localStorage.setItem("pixelnews:onboardingDone", "true");
    await router.push("/feed");
  }

  return (
    <main className="screen centered">
      <section className="stack">
        <p className="eyebrow">Самое важное</p>
        <h1>Что вам интересно?</h1>
        <TopicSelector topics={topics} onComplete={complete} />
      </section>
    </main>
  );
}
