using System.Text.Json;
using TechnicalKnowledgeBase.Server;
using TechnicalKnowledgeBase.Storage;

// Each branch supplies the opposite order. Equal branch votes tie before the cue
// under test, and the ordinal anchor key then makes the control rank reproducible.
var outcomes = new List<object>();
var failed = 0;
SearchHit Source(string id, string language = "en", string text = "Observation",
    string title = "Manual", string equipment = "", int page = 12) =>
    new(id, id, id, title, text, text, language, "R1", page, null, "", null, "demo", equipment, "pdf", "", 0, false);

void Check(string name, string query, SearchHit first, SearchHit second, string expected, string? filter = null)
{
    var hits = HybridRanking.Rank(query, [first, second], [second, first], filter);
    var pass = hits.Length == 2 && hits[0].AnchorId == expected;
    outcomes.Add(new { name, expected, actual = hits[0].AnchorId, pass });
    if (!pass) failed++;
}

var en = Source("a", "en");
var fr = Source("b", "fr-CA");
Check("English question with French evidence", "Check the French maintenance report.", en, fr, "b");
Check("French question with English evidence", "Relis le manuel anglais.", fr with { AnchorId = "a" }, en with { AnchorId = "b" }, "b");
Check("Reply language is independent of evidence", "Reply in French.", en, fr, "a");
Check("Explicit language filter wins", "Check the French record.", en, fr, "a", "en");
Check("Both source languages requested", "Read the English record and French manual.", en, fr, "a");
Check("Coordinated bilingual request", "Compare the English and French manual.", en, fr, "a");
Check("Bilingual literal accent and apostrophe", "Le débit d’eau", en, Source("b", text: "Flow was measured."), "b");
Check("Word boundaries in bilingual lexicon", "pressures", Source("a", text: "Expression"), Source("b", text: "Pression mesurée."), "b");
Check("Hyphenated identifier", "B‑61O9", Source("a", equipment: "B-6109"), Source("b", equipment: "B-61O9"), "b");
Check("Leading-digit manufacturer reference", "3AXD9000001234", Source("a", title: "3AXD90000012345"),
    Source("b", title: "3AXD9000001234"), "b");
Check("Dotted section heading", "Section 5.7", Source("a", text: "5.70 Supply rating"),
    Source("b", text: "Introduction\n5.7 Measurements"), "b");
Check("Heading vs body mention", "Chapitre 4.2", Source("a", text: "See 4.2 for details"),
    Source("b", text: "4.2 Conditions"), "b");
Check("Printed title page request", "Page de titre", Source("a", page: 58), Source("b", page: 3), "b");
Check("Strict leading-zero alarm code", "Code 0004", Source("a", text: "10004"),
    Source("b", text: "0004 Overload"), "b");
Console.WriteLine(JsonSerializer.Serialize(new { profile = HybridRanking.Profile, outcomes, failed },
    new JsonSerializerOptions { WriteIndented = true }));
return failed == 0 ? 0 : 1;
