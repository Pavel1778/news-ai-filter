import { useEffect, useState } from "react";
import Header from "../components/Header";
import { apiUrl } from "../lib/api";

export default function ProfilePage() {
  const [profile, setProfile] = useState<any>(null);

  useEffect(() => {
    fetch(apiUrl("/users/me/preferences")).then((response) => response.json()).then(setProfile);
  }, []);

  return (
    <main className="screen">
      <Header title="Профиль" />
      <pre>{JSON.stringify(profile, null, 2)}</pre>
    </main>
  );
}
