import "./globals.css";
import NavBar from "./nav-bar";

export const metadata = {
  title: "University Document Portal",
  description:
    "Request academic documents online: submit an application, upload supporting documents, and track its progress.",
};

export default function RootLayout({ children }) {
  return (
    <html lang="en">
      <body>
        <NavBar />
        <div className="page">{children}</div>
      </body>
    </html>
  );
}
