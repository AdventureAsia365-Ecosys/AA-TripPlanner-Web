// AA-886 — one numbered section of a legal page; `id` gives it a link target. AA-1115: its own file, shared by AA's
// legal pages (./LegalPage.tsx) and an agency's (components/AgencyLegalPage.tsx). AA-1346: the kit's LegalDocument
// section; the pages import the section and the generated AI features from here.
export { LegalAiFacts, LegalSection } from "@/ui/core/LegalDocument";
