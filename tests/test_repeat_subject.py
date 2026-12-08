"""ask_repeat.repeat_of when one card covers several items (junkie, t_5311d38b, 2026-12-08): a question about
another item is new, however alike the rest reads; the same question again is still a repeat.

Shapes only: the three questions are written in the form of the real ones (item number, SKU, offer id,
price, the same four choices); descriptions and ids are made up."""
from test_turn_end_pushes import ROOT, _load

ask_repeat = _load("conduit_push.ask_repeat", ROOT / "ask_repeat.py")

FIRST = {"id": "P10", "status": "answered", "created_at": 1,
         "text": "Junkie · t_aaaa1111: #342 collector kit. eBay draft $79.99 UNPUBLISHED (fits $237 room). No sold comps. "
                 "Est. net ~$55. Recommend hold or lower ask ~$55-65, not $79.99.",
         "choices": '["Hold #342 (recommended)", "Publish eBay draft at $79.99 as written", '
                    '"New price (reply with $)", "Skip / Depop later"]',
         "answer": "Publish eBay draft at $79.99 as written"}
SECOND = {"id": "P11", "status": "answered", "created_at": 2,
          "text": "Junkie · t_aaaa1111 · asset #339 only (SKU ROI-339, offer 111111111011): final UNPUBLISHED draft is "
                  "$89.99 FIXED + BO decline $70. Title and description updated; NEW, 1 photo.",
          "choices": '["Yes - publish ROI-339 offer 111111111011 at $89.99 now", "No - keep ROI-339 unpublished", '
                     '"Set a different price for ROI-339 (name $)", "Rewrite ROI-339 copy first (say what)"]',
          "answer": "Yes - publish ROI-339 offer 111111111011 at $89.99 now"}
THIRD_TEXT = ("#349 collector set (SKU ROI-349, offer 222222222011). Unpublished eBay draft at $64.99 fixed, "
              "best-offer auto-decline $49. NEW, 3 photos. Est. net ~$38. Cap left after #339 is ~$67, so $64.99 fits.")
THIRD_CHOICES = ["Hold #349 unpublished for now", "Publish eBay draft at $64.99 as written",
                 "Publish at a new price (type the $)", "Skip eBay / Depop later"]


def _choices(row):
    import json
    return json.loads(row["choices"])


def test_a_question_about_another_item_on_the_same_card_is_new():
    assert ask_repeat.repeat_of(THIRD_TEXT, THIRD_CHOICES, [FIRST, SECOND]) is None


def test_the_same_question_again_is_still_a_repeat():
    for row in (FIRST, SECOND):
        text = row["text"].split(": ", 1)[1]
        hit = ask_repeat.repeat_of(text, _choices(row), [FIRST, SECOND])
        assert hit is not None and hit[0]["id"] == row["id"], row["id"]


def test_his_answer_offered_again_for_the_same_item_is_a_repeat():
    hit = ask_repeat.repeat_of("Still the #342 kit: publish now?", ["Publish eBay draft at $79.99 as written", "Hold"], [FIRST])
    assert hit == (FIRST, "answer")


def test_a_choice_at_another_amount_is_not_the_answer_he_gave():
    assert ask_repeat.repeat_of("The #342 kit draft was repriced.", ["Publish eBay draft at $69.99 as written", "Hold"],
                                [FIRST]) is None


def test_an_added_fee_alone_does_not_make_a_repeat_new():
    earlier = {"id": "P20", "status": "answered", "created_at": 1,
               "text": "File the late form from the company to the vendor for Box 1 $16,326.25 (paid in January; form on "
                       "file). E-file through the service and deliver the recipient copy. Due last month; a small late "
                       "penalty may apply.",
               "choices": '["OK - e-file and deliver now", "Hold - do not file yet"]', "answer": "Hold - do not file yet"}
    again = ("File the late form from the company to the vendor for Box 1 $16,326.25 (paid in January; form on file). "
             "E-file through the service and deliver the recipient copy. Due last month; late penalty ~$140-$340 may apply.")
    assert ask_repeat.repeat_of(again, ["OK - try e-file now", "Hold - do not file yet"], [earlier]) is not None


def test_a_new_item_already_mentioned_in_the_earlier_question_is_still_new():
    earlier = {"id": "P30", "status": "answered", "created_at": 1,
               "text": "#349 collector set. Unpublished draft at $64.99. Cap left after #342 is ~$67.",
               "choices": '["Hold #349 unpublished for now", "Publish at $64.99"]', "answer": "Hold #349 unpublished for now"}
    assert ask_repeat.repeat_of("#342 collector kit. Unpublished draft at $79.99.",
                                ["Hold #342 unpublished for now", "Publish at $79.99"], [earlier]) is None


def test_a_token_in_only_one_question_never_makes_a_repeat_new():
    earlier = {"id": "P40", "status": "answered", "created_at": 1,
               "text": "The filing for the vendor is late. E-file now or hold?",
               "choices": '["OK - e-file now", "Hold - do not file yet"]', "answer": "Hold - do not file yet"}
    for token in ("HTTP-404", "FY-2026", "Dec-08", "sha-256", "SKU-less 1733680000", "5551234567", "$100000000"):
        hit = ask_repeat.repeat_of(f"The filing for the vendor is late ({token}). E-file now or hold?",
                                   ["OK - e-file now", "Hold - do not file yet"], [earlier])
        assert hit is not None, token


def test_only_item_markers_are_subjects():
    assert ask_repeat.items("Fresh code M5P2 or 482913 after the tap") == set()
    for text in ("FY-2026", "HTTP-404", "at 1733680000", "call 5551234567", "$ 100000000", "offer 222222222011",
                 "TY2025", "ABC-2025", "HTTP#404"):
        assert ask_repeat.items(text) == set(), text
    assert ask_repeat.items("Junkie · t_aaaa1111: #349 (SKU ROI-349, offer 222222222011) at $64.99") == {"349"}
    assert ask_repeat.items("final draft (SKU ROI-342)") == ask_repeat.items("the ROI-342 kit") == ask_repeat.items("#0342") == {"342"}
    assert ask_repeat.items("SKU PRODUCT-349") == {"349"}
    assert ask_repeat.subject("text names #342", ["Hold #349", "Publish"]) == {"349"}  # the choices decide
    assert ask_repeat.subject("text names #342", '["Hold", "Publish"]') == {"342"}  # else the text; JSON too
    assert ask_repeat.amounts("at $1,064.99 or €12 or $80 or €12,50") == {"1064.99", "12.00", "80.00", "12.50"}


def test_a_new_item_whose_choices_name_an_offer_id_is_new():
    assert ask_repeat.repeat_of(
        "#349 collector kit. eBay draft $64.99 UNPUBLISHED (fits $237 room). No sold comps. "
        "Est. net ~$38. Recommend hold or lower ask ~$38-48, not $64.99.",
        ["Yes - publish ROI-349 offer 222222222011 at $64.99 now", "No - keep ROI-349 unpublished"], [FIRST]) is None


def test_the_same_item_with_a_new_offer_id_is_still_a_repeat():
    hit = ask_repeat.repeat_of(SECOND["text"].split(": ", 1)[1],
                               ["Yes - publish ROI-339 offer 333333333011 at $89.99 now", "No - keep ROI-339 unpublished"],
                               [SECOND])
    assert hit is not None and hit[0] is SECOND


def test_tokens_that_differ_on_both_sides_never_make_a_repeat_new():
    for one, two in (("FY-2026", "FY-2027"), ("HTTP-404", "HTTP-500"), ("1733680000", "1733766400")):
        earlier = {"id": "P41", "status": "answered", "created_at": 1,
                   "text": f"The filing for the vendor is late ({one}). E-file now or hold?",
                   "answer": "Hold - do not file yet"}
        assert ask_repeat.repeat_of(f"The filing for the vendor is late ({two}). E-file now or hold?",
                                    ["OK - e-file now", "Hold - do not file yet"], [earlier]) is not None, one


def test_the_same_item_under_its_sku_is_still_a_repeat():
    hit = ask_repeat.repeat_of("Still the SKU ROI-342 kit: publish now?", ["Publish eBay draft at $79.99 as written", "Hold"],
                               [FIRST])
    assert hit == (FIRST, "answer")
    assert ask_repeat.repeat_of("Still the ROI-342 kit: publish now?", ["Publish eBay draft at $79.99 as written", "Hold"],
                                [FIRST]) == (FIRST, "answer")


def test_a_new_item_named_after_the_previous_one_is_new():
    earlier = dict(FIRST, text="#342 collector kit. eBay draft $79.99 UNPUBLISHED (fits $237 room). No sold comps. "
                               "Est. net ~$55. Recommend hold or lower ask ~$55-65, not $79.99.")
    assert ask_repeat.repeat_of("After #342: #349 collector kit. eBay draft $64.99 UNPUBLISHED (fits $237 room). No sold "
                                "comps. Est. net ~$38. Recommend hold or lower ask ~$55-65, not $64.99.",
                                ["Hold #349 (recommended)", "Publish eBay draft at $64.99 as written"], [earlier]) is None


def test_the_same_amount_written_two_ways_is_his_answer():
    hit = ask_repeat.repeat_of("Still the #342 kit: publish now?", ["Publish eBay draft at $79.990 as written", "Hold"], [FIRST])
    assert hit == (FIRST, "answer")


def test_malformed_rows_never_raise():
    rows = [{"id": "P1", "status": "answered", "answer": "Hold", "text": None, "choices": None},
            {"id": "P2", "status": "answered", "answer": "Publish #342", "choices": ["Publish #342"]},
            {"id": "P3", "status": "open"}, {}]
    assert ask_repeat.repeat_of(None, None, rows) is None
    assert ask_repeat.repeat_of("#349 publish?", ["Publish #349", "Hold"], rows) is None


def test_hash_numbers_that_are_not_items():
    for text in ("HTTP #404", "PR #35300", "FY #2026", "#2024", "step #12", "error #500", "#333333333011",
                 "item 333333333011"):
        assert ask_repeat.items(text) == set(), text
    for one, two in (("HTTP #404", "HTTP #500"), ("PR #35300", "PR #36000"), ("FY #2026", "FY #2027")):
        earlier = {"id": "P42", "status": "answered", "created_at": 1,
                   "text": f"The filing for the vendor is late ({one}). E-file now or hold?",
                   "choices": '["OK - e-file now", "Hold - do not file yet"]', "answer": "Hold - do not file yet"}
        assert ask_repeat.repeat_of(f"The filing for the vendor is late ({two}). E-file now or hold?",
                                    ["OK - e-file now", "Hold - do not file yet"], [earlier]) is not None, one


def test_a_new_offer_id_in_the_choice_does_not_hide_the_item():
    hit = ask_repeat.repeat_of("asset #339 only (SKU ROI-339, offer #333333333011): final UNPUBLISHED draft is $89.99.",
                               ["Yes - publish #333333333011 at $89.99 now", "No - keep unpublished"], [SECOND])
    assert hit is not None and hit[0] is SECOND


def test_item_number_written_out_is_an_item():
    for text in ("item number 349", "asset number 339", "lot number 120", "items 349", "item no. 349", "item #349"):
        assert ask_repeat.items(text), text
    assert ask_repeat.repeat_of(
        "item number 349 collector kit. eBay draft $64.99 UNPUBLISHED (fits $237 room). "
        "No sold comps. Est. net ~$38. Recommend hold or lower ask ~$38-48, not $64.99.",
        ["Hold (recommended)", "Publish eBay draft at $64.99 as written"], [FIRST]) is None


def test_a_huge_amount_never_raises():
    assert ask_repeat.amounts("$" + "9" * 400) in ({"inf"}, set())


def test_item_number_with_a_hash_is_an_item():
    for text in ("item number #349", "asset number #339", "lot number #120", "SKU number #349", "item no #349"):
        assert ask_repeat.items(text), text
    assert ask_repeat.repeat_of(
        "item number #349 collector kit. eBay draft $64.99 UNPUBLISHED (fits $237 room). "
        "No sold comps. Est. net ~$38. Recommend hold or lower ask ~$38-48, not $64.99.",
        ["Hold item number #349 (recommended)", "Publish eBay draft at $64.99 as written"], [FIRST]) is None


def test_a_new_item_named_only_in_the_text_is_new_when_it_comes_first():
    assert ask_repeat.repeat_of(
        "#349 collector kit, after #342. eBay draft $64.99 UNPUBLISHED (fits $237 room). No sold comps. "
        "Est. net ~$38. Recommend hold or lower ask ~$55-65, not $64.99.",
        ["Hold (recommended)", "Publish eBay draft at $64.99 as written"], [FIRST]) is None
    # Known limit: when no choice names an item, the first item in the text is the subject, so a question
    # that opens with the previous item reads as about that item. Naming the item in a choice fixes it.
    lead = ("After #342: #349 collector kit. eBay draft $64.99 UNPUBLISHED (fits $237 room). No sold comps. "
            "Est. net ~$38. Recommend hold or lower ask ~$55-65, not $64.99.")
    assert ask_repeat.repeat_of(lead, ["Hold #349 (recommended)", "Publish eBay draft at $64.99 as written"], [FIRST]) is None


def test_a_number_later_in_the_text_never_makes_a_repeat_new():
    earlier = {"id": "P22", "status": "answered", "created_at": 1,
               "text": "File the late form from the company to the vendor for Box 1 (paid in January; form on file). "
                       "E-file through the service and deliver the recipient copy. Due last month; a small late "
                       "penalty may apply.",
               "choices": ["OK - e-file and deliver now", "Hold - do not file yet"], "answer": "Hold - do not file yet"}
    for extra in (" See line item #1040.", " See line-item 120.", " Form #1040.", " Invoice #1234.", " IRS-1040 applies.",
                  " PIN-1234 sent.", " Issue number #1234."):
        assert ask_repeat.repeat_of(earlier["text"] + extra, ["OK - try e-file now", "Hold - do not file yet"],
                                    [earlier]) is not None, extra


def test_more_item_labels_and_grouped_skus():
    for text in ("Item number: 349", "SKU number: 349", "asset no: 339"):
        assert ask_repeat.items(text) == {"349"} or ask_repeat.items(text) == {"339"}, text
    for text in ("AB-11111-22222", "ROI-12345-67890", "IRS-1040", "PIN-1234", "OTP-48291", "Form #1040", "Invoice #1234"):
        assert ask_repeat.items(text) == set(), text


def test_line_items_codes_and_pull_requests_are_not_items():
    for text in ("See line item 12.", "item 16", "items 12", "a lot 12", "pull request #353", "#482913",
                 "OTP-482913", "item #12-34567-89012", "SKU #12-34567-89012", "asset #13-99999-11111"):
        assert ask_repeat.items(text) == set(), text
    earlier = {"id": "P21", "status": "answered", "created_at": 1,
               "text": "File the late form from the company to the vendor for Box 1 (paid in January; form on file). "
                       "E-file through the service and deliver the recipient copy. Due last month; a small late "
                       "penalty may apply.",
               "choices": ["OK - e-file and deliver now", "Hold - do not file yet"], "answer": "Hold - do not file yet"}
    assert ask_repeat.repeat_of(earlier["text"] + " See line item 12.", ["OK - try e-file now", "Hold - do not file yet"],
                                [earlier]) is not None
    hit = ask_repeat.repeat_of("asset #339 only (SKU ROI-339, item #13-99999-11111): final UNPUBLISHED draft is $89.99.",
                               ["Yes - publish ROI-339 offer #13-99999-11111 at $89.99 now", "No - keep ROI-339 unpublished"],
                               [SECOND])
    assert hit is not None and hit[0] is SECOND


def test_choices_given_as_a_json_string_are_read_whole():
    assert ask_repeat.repeat_of("Still the #342 kit: publish now?", '["Publish eBay draft at $79.99 as written", "Hold"]',
                                [FIRST]) == (FIRST, "answer")


def test_odd_created_at_values_never_raise():
    rows = [dict(FIRST, created_at="2026-12-08"), dict(SECOND, created_at=None), dict(FIRST, id="P12", created_at=3),
            dict(FIRST, id="P13", created_at=10 ** 400)]
    assert ask_repeat.repeat_of(THIRD_TEXT, THIRD_CHOICES, rows) is None


def test_an_id_written_in_groups_is_not_an_item():
    assert ask_repeat.items("offer #12-34567-89012") == set()
    hit = ask_repeat.repeat_of("asset #339 only (SKU ROI-339, offer #12-34567-89012): final UNPUBLISHED draft is $89.99.",
                               ["Yes - publish ROI-339 offer #13-99999-11111 at $89.99 now", "No - keep ROI-339 unpublished"],
                               [SECOND])
    assert hit is not None and hit[0] is SECOND


def test_line_items_and_plurals_after_a_hash_are_not_items():
    for text in ("See line item #1040.", "line-item 120", "line items #120", "forms #1040", "pull requests #353",
                 "errors #500", "tickets #360", "invoices #1234", "order #1234"):
        assert ask_repeat.items(text) == set(), text
    assert ask_repeat.repeat_of("See line item #1040. Still the #342 kit: publish now?",
                                ["Publish eBay draft at $79.99 as written", "Hold"], [FIRST]) == (FIRST, "answer")
    assert ask_repeat.repeat_of(FIRST["text"], ["Publish eBay draft at $79.99 as written", "Hold line-item 120"],
                                [FIRST]) == (FIRST, "answer")


def test_a_label_behind_punctuation_still_marks_a_non_item():
    for text in ("See line item (#1040).", "Form: #1040", "Order: #1234", "error (#500)", "PR: #353", "schedule #1040",
                 "case #1234", "account #12345", "CASE-1234", "REF-12345", "TICKET-360", "line  item #1040", "boxes #1040"):
        assert ask_repeat.items(text) == set(), text
    for text in ("item numbers #349", "item #: 349", "Hold #349", "(#349)", "asset #339"):
        assert ask_repeat.items(text), text
    assert ask_repeat.repeat_of("See line item (#1040). Still the #342 kit: publish now?",
                                ["Publish eBay draft at $79.99 as written", "Hold"], [FIRST]) == (FIRST, "answer")


def test_a_label_in_the_sentence_before_does_not_hide_an_item():
    assert ask_repeat.items("Hold the room. #349 collector kit") == {"349"}
    assert ask_repeat.items("Check the order; #349 next") == {"349"}


def test_a_word_ending_in_s_is_not_cut_to_a_label():
    # "vs" is not "v", and "press" is not "pres": the number after them stays an item.
    from ask_repeat import _singular, _NOT_ITEM_WORD
    assert not (_singular("vs") & _NOT_ITEM_WORD)
    assert not (_singular("press") & _NOT_ITEM_WORD)
    assert _singular("policies") & _NOT_ITEM_WORD
    assert _singular("boxes") & _NOT_ITEM_WORD


def test_plural_labels_after_review():
    from ask_repeat import _singular, _NOT_ITEM_WORD
    assert not (_singular("pres") & _NOT_ITEM_WORD)
    assert _singular("nos") & _NOT_ITEM_WORD and _singular("cases") & _NOT_ITEM_WORD
