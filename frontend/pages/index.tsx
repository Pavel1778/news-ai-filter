import { useEffect } from "react";
import { useRouter } from "next/router";
import Loader from "../components/Loader";

export default function IndexPage() {
  const router = useRouter();

  useEffect(() => {
    const done = window.localStorage.getItem("pixelnews:onboardingDone") === "true";
    router.replace(done ? "/feed" : "/onboarding");
  }, [router]);

  return <Loader />;
}
