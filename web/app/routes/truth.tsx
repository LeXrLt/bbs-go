import { useLoaderData } from "react-router"
import { TruthPage } from "@/components/truth/truth-page"
import { getTruthWindow } from "@/lib/api/truth"
import { useDocumentTitle } from "@/lib/use-document-title"
import "@/styles/truth.css"

async function load(request: Request) {
  try {
    return { ...(await getTruthWindow(request)), error: false }
  } catch {
    return { end: "", items: [], error: true }
  }
}
export async function loader({ request }: { request: Request }) {
  return load(request)
}
export async function clientLoader({ request }: { request: Request }) {
  return load(request)
}
export function meta() {
  return [{ title: "Truth Social" }]
}
export default function TruthRoute() {
  useDocumentTitle("Truth Social")
  const data = useLoaderData<typeof loader>()
  return <TruthPage key={data.end} {...data} />
}
