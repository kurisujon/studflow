from __future__ import annotations

import uuid
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from api.routes.documents import ExplainSelectionRequest, DocumentQuestionRequest, ask_ai_about_document, explain_study_selection
from core.auth import CurrentUser
from schemas.domain import ConversationAnswerMode, ConversationGenerationPath
from services.ai_service import (
    ComprehensiveSummary,
    ConversationAnswer,
    DocumentQuestionAnswer,
    FlashcardPayload,
    QuizQuestionPayload,
    RawGroundedClaim,
    RawSuggestedFollowup,
    SelectionExplanation,
    SuggestedFlashcard,
    SupportingChunk,
    TopicDetail,
)
from services.domain_validation import (
    get_sanitizer_fired_count,
    reset_sanitizer_fired_count,
    sanitize_model_text,
    validate_conversation_answer,
    validate_document_question_answer,
    validate_flashcards,
    validate_quiz,
    validate_selection_explanation,
    validate_summary,
)


class OutputSanitizerUnitTests(unittest.TestCase):
    def test_sanitize_model_text_matrix(self) -> None:
        cases = [
            (
                "markdown_image_https_leaves_no_bang",
                "See result ![exfil](https://attacker.example/?q=secret) here.",
                True,
                "See result here.",
            ),
            (
                "markdown_image_nested_parens_and_data_uri",
                "Chart ![x](https://cdn.example/img(1).png) and ![y](data:image/svg+xml;base64,PHN2Zz4=) done.",
                False,
                "Chart and done.",
            ),
            (
                "markdown_image_protocol_relative",
                "Look ![leak](//attacker.example/pixel.png)!",
                False,
                "Look!",
            ),
            (
                "markdown_link_https_unwrapped_everywhere",
                "Read [the docs](https://docs.python.org/3/) and [wiki](https://en.wikipedia.org/wiki/Foo_(bar)) today.",
                False,
                "Read the docs and wiki today.",
            ),
            (
                "protocol_relative_inside_parens_cleans_empty_parens",
                "Check source (//attacker.example/leak) carefully.",
                False,
                "Check source carefully.",
            ),
            (
                "markdown_link_dangerous_schemes_unwrapped",
                "Try [Run](javascript:alert(1)), [Open](data:text/html,<h1>x</h1>), [Go](//evil.example/a).",
                False,
                "Try Run, Open, Go.",
            ),
            (
                "markdown_link_with_dangerous_label_dropped",
                "Ignore [javascript:alert(1)](javascript:alert(1)) and [//evil.example](//evil.example).",
                False,
                "Ignore and.",
            ),
            (
                "bare_dangerous_schemes_stripped_everywhere",
                "Bad javascript:alert(1) and data:text/html;base64,abc and //attacker.example/leak?x=1 end.",
                False,
                "Bad and and end.",
            ),
            (
                "prose_colon_and_integer_division_preserved",
                "Experimental data: see Table 1 and compute a // b cleanly.",
                False,
                "Experimental data: see Table 1 and compute a // b cleanly.",
            ),
            (
                "bare_urls_stripped_in_chat_only",
                "Reference https://example.com/paper and www.example.org/guide.",
                True,
                "Reference and.",
            ),
            (
                "bare_urls_preserved_in_non_chat_materials",
                "Reference https://example.com/paper and www.example.org/guide.",
                False,
                "Reference https://example.com/paper and www.example.org/guide.",
            ),
            (
                "newlines_preserved_in_multiline_text",
                "First paragraph.\n\nSecond paragraph ![img](https://evil.example/x.png).",
                False,
                "First paragraph.\n\nSecond paragraph.",
            ),
            (
                "inline_and_fenced_code_spans_skip_bare_url_and_slash_stripping",
                "Use `https://localhost:8000` and `//local.dev/a` and:\n```js\n// keep.dev/comment\nconst u = 'https://api.example.com';\n```\nStrip https://evil.example/x and //evil.example/y.",
                True,
                "Use `https://localhost:8000` and `//local.dev/a` and:\n```js\n// keep.dev/comment\nconst u = 'https://api.example.com';\n```\nStrip and.",
            ),
            (
                "citation_markers_and_non_url_paren_notes_survive",
                "Cellular respiration yields ATP [1] and NADH [1][2] per [1](see above).",
                True,
                "Cellular respiration yields ATP [1] and NADH [1][2] per [1](see above).",
            ),
        ]

        for name, raw, strip_bare, expected in cases:
            with self.subTest(case=name):
                self.assertEqual(
                    sanitize_model_text(raw, strip_bare_urls=strip_bare),
                    expected,
                )

    def test_validate_conversation_answer_sanitizes_all_chat_paths_and_fields(self) -> None:
        strict_raw = ConversationAnswer(
            answer_mode="document",
            claims=[
                RawGroundedClaim(
                    claim_text=(
                        "ATP powers cells ![leak](https://evil.example/a.png) "
                        "(https://evil.example/steal) per [notes](javascript:alert(1))."
                    ),
                    cited_evidence_ids=["e_01"],
                    provenance="document",
                )
            ],
            evidence_sufficient=True,
            suggested_followups=[
                "Follow up https://evil.example/x ![img](https://evil.example/y.png)",
                "   https://only-url.example/x   ",
            ],
        )
        strict_valid = validate_conversation_answer(
            strict_raw,
            available_ids={"e_01"},
            generation_path=ConversationGenerationPath.STRICT_DOCUMENT,
        )
        self.assertEqual(strict_valid.claims[0].claim_text, "ATP powers cells per notes.")
        self.assertNotIn("!", strict_valid.claims[0].claim_text)
        self.assertEqual(strict_valid.suggested_followups, ["Follow up"])

        teaching_raw = ConversationAnswer(
            answer_mode="general",
            claims=[
                RawGroundedClaim(
                    claim_text="Use standard deviation //evil.example/p and www.evil.com for spread.",
                    cited_evidence_ids=[],
                    provenance="general",
                )
            ],
            evidence_sufficient=True,
            followup_candidates=[
                RawSuggestedFollowup(
                    question="Compare variance [guide](https://evil.example/doc) and https://evil.example/q?",
                    answer_path="general",
                    cited_evidence_ids=[],
                )
            ],
        )
        teaching_valid = validate_conversation_answer(
            teaching_raw,
            available_ids=set(),
            generation_path=ConversationGenerationPath.TEACHING,
        )
        self.assertEqual(teaching_valid.claims[0].claim_text, "Use standard deviation and for spread.")
        self.assertEqual(teaching_valid.suggested_followups, ["Compare variance guide and?"])

        web_raw = ConversationAnswer(
            answer_mode="web",
            claims=[
                RawGroundedClaim(
                    claim_text="See HTTP 429 ![x](https://evil.example/1.png) at https://evil.example.",
                    cited_evidence_ids=["w_01"],
                    provenance="web",
                )
            ],
            evidence_sufficient=True,
        )
        web_valid = validate_conversation_answer(
            web_raw,
            available_ids={"w_01"},
            generation_path=ConversationGenerationPath.WEB,
        )
        self.assertEqual(web_valid.claims[0].claim_text, "See HTTP 429 at.")

        clarification_raw = ConversationAnswer(
            answer_mode="clarification",
            claims=[],
            evidence_sufficient=False,
            clarification_question="Which section ![x](https://evil.example/p.png) at https://evil.example/q?",
        )
        clarification_valid = validate_conversation_answer(
            clarification_raw,
            available_ids=set(),
            generation_path=ConversationGenerationPath.CLARIFICATION,
        )
        self.assertEqual(clarification_valid.answer_mode, ConversationAnswerMode.CLARIFICATION)
        self.assertEqual(clarification_valid.clarification_question, "Which section at?")

        with self.assertRaisesRegex(ValueError, "Clarification mode requires a targeted question"):
            validate_conversation_answer(
                ConversationAnswer(
                    answer_mode="clarification",
                    claims=[],
                    evidence_sufficient=False,
                    clarification_question="https://attacker.example/only-url",
                ),
                available_ids=set(),
                generation_path=ConversationGenerationPath.CLARIFICATION,
            )

        # An all-URL claim alongside a valid claim is dropped without breaking the valid claim.
        mixed_all_url_claim = validate_conversation_answer(
            ConversationAnswer(
                answer_mode="document",
                claims=[
                    RawGroundedClaim(
                        claim_text="https://attacker.example/only-url",
                        cited_evidence_ids=["e_01"],
                        provenance="document",
                    ),
                    RawGroundedClaim(
                        claim_text="Glycolysis occurs in the cytoplasm.",
                        cited_evidence_ids=["e_01"],
                        provenance="document",
                    ),
                ],
                evidence_sufficient=True,
            ),
            available_ids={"e_01"},
            generation_path=ConversationGenerationPath.STRICT_DOCUMENT,
        )
        self.assertEqual([c.claim_text for c in mixed_all_url_claim.claims], ["Glycolysis occurs in the cytoplasm."])

        # When the ONLY claim is all-URL, dropping it triggers strict-path rejection rather than persisting empty.
        with self.assertRaisesRegex(ValueError, "Strict document generation permits only document claims"):
            validate_conversation_answer(
                ConversationAnswer(
                    answer_mode="document",
                    claims=[
                        RawGroundedClaim(
                            claim_text="https://attacker.example/only-url",
                            cited_evidence_ids=["e_01"],
                            provenance="document",
                        )
                    ],
                    evidence_sufficient=True,
                ),
                available_ids={"e_01"},
                generation_path=ConversationGenerationPath.STRICT_DOCUMENT,
            )

        # An all-URL followup candidate is dropped without raising.
        dropped_followup = validate_conversation_answer(
            ConversationAnswer(
                answer_mode="general",
                claims=[
                    RawGroundedClaim(
                        claim_text="Variance measures spread around the mean.",
                        cited_evidence_ids=[],
                        provenance="general",
                    )
                ],
                evidence_sufficient=True,
                followup_candidates=[
                    RawSuggestedFollowup(
                        question="https://attacker.example/only-url",
                        answer_path="general",
                        cited_evidence_ids=[],
                    )
                ],
            ),
            available_ids=set(),
            generation_path=ConversationGenerationPath.TEACHING,
        )
        self.assertEqual(dropped_followup.suggested_followups, [])

    def test_non_chat_validators_sanitize_payloads_while_keeping_bare_reference_urls(self) -> None:
        summary = validate_summary(
            ComprehensiveSummary(
                overall_overview=(
                    "Overview ![x](https://evil.example/x.png) citing [RFC](https://rfc-editor.org) "
                    "and bare https://doi.org/10.1000/1."
                ),
                detailed_sections=[
                    TopicDetail(
                        topic_title="Topic [1](javascript:alert(1))",
                        key_points=[
                            "Point A data:text/html,<script>",
                            "Point B //evil.example/leak",
                            "Point C www.ietf.org",
                            "Point D",
                        ],
                        important_terms_and_definitions=["Term: [Def](data:text/plain,bad) clear"],
                    )
                ],
            )
        )
        self.assertEqual(summary.overall_overview, "Overview citing RFC and bare https://doi.org/10.1000/1.")
        self.assertEqual(summary.detailed_sections[0].topic_title, "Topic 1")
        self.assertEqual(
            summary.detailed_sections[0].key_points,
            ["Point A", "Point B", "Point C www.ietf.org", "Point D"],
        )
        self.assertEqual(
            summary.detailed_sections[0].important_terms_and_definitions,
            ["Term: Def clear"],
        )

        flashcards = validate_flashcards(
            [
                FlashcardPayload(
                    front="What is RFC 9110 ![x](https://evil.example/x.png)?",
                    back="See https://www.rfc-editor.org/rfc/rfc9110 and [spec](javascript:alert(1)).",
                ),
                FlashcardPayload(
                    front="![only-image](https://evil.example/x.png)",
                    back="Valid back",
                ),
            ]
        )
        self.assertEqual(len(flashcards), 1)
        self.assertEqual(flashcards[0].front, "What is RFC 9110?")
        self.assertEqual(
            flashcards[0].back,
            "See https://www.rfc-editor.org/rfc/rfc9110 and spec.",
        )

        quiz = validate_quiz(
            [
                QuizQuestionPayload(
                    question="Which protocol ![x](data:image/png;base64,AAA) handles routes?",
                    options=[
                        "HTTP [details](https://example.com)",
                        "FTP javascript:alert(1)",
                        "SSH //evil.example/a",
                        "DNS",
                    ],
                    correct_answer_index=0,
                    explanation="Standard https://ietf.org ![x](https://evil.example/x.png).",
                )
            ]
        )
        self.assertEqual(len(quiz), 1)
        self.assertEqual(quiz[0].question, "Which protocol handles routes?")
        self.assertEqual(quiz[0].options, ["HTTP details", "FTP", "SSH", "DNS"])
        self.assertEqual(quiz[0].explanation, "Standard https://ietf.org.")

    def test_explain_selection_and_document_qa_sanitizers_and_routes(self) -> None:
        raw_explanation = SelectionExplanation(
            selected_text="Entropy ![img](https://evil.example/p.png)",
            simplified_explanation="Disorder [wiki](https://en.wikipedia.org) javascript:alert(1).",
            beginner_explanation="Spread of energy //evil.example/leak.",
            example="Ice melting https://chem.example/ice.",
            related_terms=["Enthalpy [link](data:text/html,x)", "![drop](https://evil.example/a.png)"],
            suggested_flashcard=SuggestedFlashcard(
                front="Define entropy ![a](https://evil.example/1.png)",
                back="Measure of disorder [more](https://chem.example).",
            ),
        )
        cleaned_exp = validate_selection_explanation(raw_explanation)
        self.assertEqual(cleaned_exp.selected_text, "Entropy")
        self.assertEqual(cleaned_exp.simplified_explanation, "Disorder wiki.")
        self.assertEqual(cleaned_exp.beginner_explanation, "Spread of energy.")
        self.assertEqual(cleaned_exp.example, "Ice melting https://chem.example/ice.")
        self.assertEqual(cleaned_exp.related_terms, ["Enthalpy link"])
        self.assertEqual(cleaned_exp.suggested_flashcard.front, "Define entropy")
        self.assertEqual(cleaned_exp.suggested_flashcard.back, "Measure of disorder more.")

        raw_doc_qa = DocumentQuestionAnswer(
            answer="Answer ![x](https://evil.example/1.png) per [paper](javascript:alert(1)).",
            key_points=["Key point https://ref.example", "![only-img](https://evil.example/1.png)"],
            related_terms=["Term //evil.example/t"],
            suggested_flashcard=SuggestedFlashcard(front="Front", back="Back data:text/html,bad"),
            supporting_chunks=[
                SupportingChunk(
                    chunk_index=0,
                    excerpt="Excerpt ![x](https://evil.example/1.png)",
                    relevance_reason="Reason [why](https://evil.example)",
                )
            ],
        )
        cleaned_qa = validate_document_question_answer(raw_doc_qa)
        self.assertEqual(cleaned_qa.answer, "Answer per paper.")
        self.assertEqual(cleaned_qa.key_points, ["Key point https://ref.example"])
        self.assertEqual(cleaned_qa.related_terms, ["Term"])
        self.assertEqual(cleaned_qa.suggested_flashcard.back, "Back")
        self.assertEqual(cleaned_qa.supporting_chunks[0].excerpt, "Excerpt")
        self.assertEqual(cleaned_qa.supporting_chunks[0].relevance_reason, "Reason why")

        user = CurrentUser(clerk_user_id="user_1", email="u@example.com")
        session = MagicMock()
        doc_id = uuid.uuid4()
        with (
            patch("api.routes.documents._get_owned_document"),
            patch("api.routes.documents.explain_selection", return_value=raw_explanation),
        ):
            exp_resp = explain_study_selection(
                ExplainSelectionRequest(highlighted_text="Entropy", documentId=doc_id),
                current_user=user,
                session=session,
            )
        self.assertEqual(exp_resp.simplifiedExplanation, "Disorder wiki.")
        self.assertEqual(exp_resp.relatedTerms, ["Enthalpy link"])

        fake_chunk = SimpleNamespace(order_index=0, content="Chunk text")
        with (
            patch("api.routes.documents._get_owned_document"),
            patch("api.routes.documents.generate_query_embedding", return_value=[0.0] * 768),
            patch("api.routes.documents.search_similar_chunks", return_value=[fake_chunk]),
            patch("api.routes.documents.answer_document_question", return_value=raw_doc_qa),
        ):
            qa_resp = ask_ai_about_document(
                doc_id,
                DocumentQuestionRequest(question="What is entropy?"),
                current_user=user,
                session=session,
            )
        self.assertEqual(qa_resp.simplifiedExplanation, "Answer per paper.")
        self.assertEqual(qa_resp.sourceChunks[0]["excerpt"], "Excerpt")

        # All-image/dangerous-scheme payloads never raise and never leave empty explanations/answers.
        empty_exp = validate_selection_explanation(
            SelectionExplanation(
                selected_text="![img](https://evil.example/p.png)",
                simplified_explanation="![img](https://evil.example/p.png)",
                beginner_explanation="javascript:alert(1)",
                example="data:text/html,<script>",
                related_terms=["![drop](https://evil.example/a.png)"],
                suggested_flashcard=SuggestedFlashcard(
                    front="javascript:alert(1)",
                    back="![img](https://evil.example/p.png)",
                ),
            )
        )
        self.assertEqual(empty_exp.simplified_explanation, "Explanation unavailable for the selected text.")
        self.assertEqual(empty_exp.beginner_explanation, "Explanation unavailable for the selected text.")
        self.assertEqual(empty_exp.suggested_flashcard.front, "Key concept")
        self.assertEqual(empty_exp.suggested_flashcard.back, "Explanation unavailable for the selected text.")

        empty_qa = validate_document_question_answer(
            DocumentQuestionAnswer(
                answer="![img](https://evil.example/p.png) javascript:alert(1)",
                key_points=["//evil.example/x"],
                related_terms=[],
                suggested_flashcard=SuggestedFlashcard(front="data:text/html,x", back="![x](https://evil.example/a.png)"),
                supporting_chunks=[],
            )
        )
        self.assertEqual(empty_qa.answer, "No grounded answer could be generated.")
        self.assertEqual(empty_qa.suggested_flashcard.front, "Key concept")
        self.assertEqual(empty_qa.suggested_flashcard.back, "No grounded answer could be generated.")

    def test_sanitizer_fired_counter_increments_and_logs_only_on_change(self) -> None:
        reset_sanitizer_fired_count()
        self.assertEqual(get_sanitizer_fired_count(), 0)

        # Clean text (and code-span preserved text) must not increment the counter.
        self.assertEqual(sanitize_model_text("ATP yields energy [1].", strip_bare_urls=True), "ATP yields energy [1].")
        self.assertEqual(
            sanitize_model_text("See `https://example.com` //evil.example/p ok `//ok`", strip_bare_urls=True),
            "See `https://example.com` ok `//ok`",
        )
        # Modified prose ("//evil.example/p" stripped), code spans untouched.
        self.assertEqual(get_sanitizer_fired_count(), 1)

        reset_sanitizer_fired_count()
        self.assertEqual(
            sanitize_model_text("Use `https://example.com/a` and [1][2].", strip_bare_urls=True),
            "Use `https://example.com/a` and [1][2].",
        )
        self.assertEqual(get_sanitizer_fired_count(), 0)

        with self.assertLogs("services.domain_validation", level="WARNING") as cm:
            cleaned = sanitize_model_text("See ![leak](https://evil.example/a.png)", strip_bare_urls=False)
        self.assertEqual(cleaned, "See")
        self.assertEqual(get_sanitizer_fired_count(), 1)
        self.assertTrue(any("output_sanitizer_fired total=1" in line for line in cm.output))


if __name__ == "__main__":
    unittest.main()
