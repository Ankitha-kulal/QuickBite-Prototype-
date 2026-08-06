import { ChatPage } from "./pages/ChatPage";
import { ReviewerPage } from "./pages/ReviewerPage";

export function App() {
  return window.location.pathname.startsWith("/reviewer") ? <ReviewerPage /> : <ChatPage />;
}
