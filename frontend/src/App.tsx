import { Routes, Route } from "react-router-dom";
import Layout from "@/components/Layout";
import Dashboard from "@/pages/Dashboard";
import NewOntologyWizard from "@/pages/NewOntologyWizard";
import OntologyEditor from "@/pages/OntologyEditor";
import AutoOntology from "@/pages/AutoOntology";
import MatchTerms from "@/pages/MatchTerms";

function App() {
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route path="/" element={<Dashboard />} />
        <Route path="/ontologies/new" element={<NewOntologyWizard />} />
        <Route path="/ontologies/:id" element={<OntologyEditor />} />
        <Route path="/ontologies/:id/auto-ontology" element={<AutoOntology />} />
        <Route path="/ontologies/:id/matching" element={<MatchTerms />} />
      </Route>
    </Routes>
  );
}

export default App;
