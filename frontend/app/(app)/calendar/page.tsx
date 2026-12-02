import { Suspense } from "react";
import { CalendarPage } from "@/features/calendar/CalendarPage";

export default function Page() {
  return (
    <Suspense fallback={null}>
      <CalendarPage />
    </Suspense>
  );
}
