# -*- coding: utf-8 -*-
"""cheongyak_report 테스트입니다. 네트워크·텔레그램은 실제로 호출하지 않습니다.

대부분 순수 함수 테스트이고, MainTest만 네트워크를 가짜로 바꿔 main()을 처음부터 끝까지 돌립니다.

실행(레포 루트에서): python3 -W error -m unittest discover tests
"""

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
import urllib.parse
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import cheongyak_report as cr

TODAY = date(2026, 11, 13)  # 금요일


class TodayKstTest(unittest.TestCase):
    def test_date_rolls_over_at_korean_midnight_whatever_the_machine_timezone(self):
        utc = timezone.utc
        self.assertEqual(cr.today_kst(datetime(2026, 11, 14, 14, 59, tzinfo=utc)), date(2026, 11, 14))
        self.assertEqual(cr.today_kst(datetime(2026, 11, 14, 15, 0, tzinfo=utc)), date(2026, 11, 15))
        # 예약 실행 시각(18:17 UTC)은 한국에서는 이미 다음 날 새벽입니다.
        self.assertEqual(cr.today_kst(datetime(2026, 11, 14, 18, 17, tzinfo=utc)), date(2026, 11, 15))
        pacific = timezone(timedelta(hours=-8))
        self.assertEqual(cr.today_kst(datetime(2026, 11, 14, 14, 17, tzinfo=pacific)), date(2026, 11, 15))

    def test_defaults_to_now(self):
        before = datetime.now(cr.KST).date()
        self.assertIn(cr.today_kst(), (before, datetime.now(cr.KST).date()))


class QuietHoursTest(unittest.TestCase):
    def test_reads_a_start_and_an_end_hour(self):
        self.assertEqual(cr.parse_quiet_hours("23-7"), (23, 7))
        self.assertEqual(cr.parse_quiet_hours(" 0 ~ 24 "), (0, 24))

    def test_unreadable_or_empty_value_is_none(self):
        for text in ("", None, "밤", "23", "23-25", "7시-9시", "-7", "23:00-07:00"):
            with self.subTest(text=text):
                self.assertIsNone(cr.parse_quiet_hours(text))

    def at(self, hour, minute=0):
        return datetime(2026, 11, 14, hour, minute, tzinfo=cr.KST)

    def test_range_within_a_day_includes_the_start_and_excludes_the_end(self):
        self.assertEqual([cr.in_quiet_hours((1, 7), self.at(h)) for h in (0, 1, 6, 7)],
                         [False, True, True, False])
        self.assertTrue(cr.in_quiet_hours((1, 7), self.at(6, 59)))

    def test_range_can_cross_midnight(self):
        self.assertEqual([cr.in_quiet_hours((23, 7), self.at(h)) for h in (22, 23, 0, 6, 7, 12)],
                         [False, True, True, True, False, False])

    def test_hour_is_korean_whatever_the_machine_timezone(self):
        # 예약 실행 시각 18:17 UTC는 한국 시간으로 03:17입니다.
        self.assertTrue(cr.in_quiet_hours((23, 7), datetime(2026, 11, 14, 18, 17, tzinfo=timezone.utc)))
        self.assertFalse(cr.in_quiet_hours((23, 7), datetime(2026, 11, 14, 3, 17, tzinfo=timezone.utc)))

    def test_no_setting_or_an_empty_range_is_never_quiet(self):
        self.assertFalse(cr.in_quiet_hours(None, self.at(3)))
        self.assertFalse(cr.in_quiet_hours((7, 7), self.at(7)))
        self.assertTrue(cr.in_quiet_hours((0, 24), self.at(23, 59)))

    def test_defaults_to_now(self):
        self.assertTrue(cr.in_quiet_hours((0, 24)))


class NormDateTest(unittest.TestCase):
    def test_compact_and_dotted_dates_become_iso(self):
        self.assertEqual(cr.norm_date("20261105"), "2026-11-05")
        self.assertEqual(cr.norm_date("2026.11.05"), "2026-11-05")
        self.assertEqual(cr.norm_date("2026-11-05"), "2026-11-05")

    def test_non_dates_are_kept(self):
        self.assertEqual(cr.norm_date(None), "")
        self.assertEqual(cr.norm_date(""), "")
        self.assertEqual(cr.norm_date("미정"), "미정")
        self.assertEqual(cr.norm_date("2026-11-05 10:00"), "2026-11-05 10:00")


class ToIntTest(unittest.TestCase):
    def test_digits_are_extracted(self):
        self.assertEqual(cr.to_int("1,024"), 1024)
        self.assertEqual(cr.to_int(52), 52)
        self.assertEqual(cr.to_int("약 30세대"), 30)

    def test_empty_is_zero(self):
        self.assertEqual(cr.to_int(None), 0)
        self.assertEqual(cr.to_int(""), 0)


class FieldTest(unittest.TestCase):
    def test_first_truthy_value_as_string(self):
        row = {"a": "", "b": 0, "c": 15, "d": "x"}
        self.assertEqual(cr.field(row, "a", "b", "c", "d"), "15")
        self.assertEqual(cr.field(row, "missing"), "")


class RegionTest(unittest.TestCase):
    def test_short_region_drops_admin_suffix(self):
        self.assertEqual(cr.short_region("서울특별시"), "서울")
        self.assertEqual(cr.short_region("부산광역시"), "부산")
        self.assertEqual(cr.short_region("세종특별자치시"), "세종")
        self.assertEqual(cr.short_region("강원특별자치도"), "강원")
        self.assertEqual(cr.short_region("제주특별자치도"), "제주")
        self.assertEqual(cr.short_region("경기도"), "경기")
        self.assertEqual(cr.short_region("서울"), "서울")

    def test_short_region_splits_a_merged_city_into_its_regions(self):
        # 청약홈은 통합특별시 공고의 지역을 여전히 광주·전남으로 나눠 씁니다. REGION_NAMES 순서로 잇습니다.
        self.assertEqual(cr.short_region("전남광주통합특별시"), "광주·전남")
        # 시·도 이름이 하나만 든 모르는 이름은 그대로 둡니다.
        self.assertEqual(cr.short_region("서울통합특별시"), "서울통합")

    def test_short_region_shortens_four_letter_provinces(self):
        self.assertEqual(cr.short_region("충청북도"), "충북")
        self.assertEqual(cr.short_region("충청남도"), "충남")
        self.assertEqual(cr.short_region("전라남도"), "전남")
        self.assertEqual(cr.short_region("경상북도"), "경북")
        self.assertEqual(cr.short_region("경상남도"), "경남")
        self.assertEqual(cr.short_region("전북특별자치도"), "전북")

    def test_city_of_address(self):
        self.assertEqual(cr.city_of("경기도 의정부시 의정부동 224-5번지 일원"), "의정부시")
        self.assertEqual(cr.city_of("경기도 수원시 영통구 이의동"), "수원시")
        self.assertEqual(cr.city_of("경기도 시흥시 거모동"), "시흥시")
        self.assertEqual(cr.city_of("경기도 화성특례시 동탄2택지개발지구"), "화성시")
        self.assertEqual(cr.city_of("경기도 양평군 양평읍"), "양평군")
        self.assertEqual(cr.city_of("강원특별자치도 춘천시"), "춘천시")
        self.assertEqual(cr.city_of("전남광주통합특별시 진도군 진도읍 교동리"), "진도군")
        self.assertEqual(cr.city_of("파주메디컬클러스터 도시개발구역 A2BL (경기도 파주시 서패동 432번지"), "파주시")

    def test_city_of_address_without_a_province_city(self):
        self.assertEqual(cr.city_of("서울특별시 영등포구 문래동3가 27-1번지 일원"), "")
        self.assertEqual(cr.city_of("인천광역시 강화군 강화읍"), "")
        self.assertEqual(cr.city_of("세종특별자치시 산울동"), "")
        self.assertEqual(cr.city_of("전남광주통합특별시 광산구 하산동"), "")
        self.assertEqual(cr.city_of("경기도 수원시영통구 이의동"), "")
        self.assertEqual(cr.city_of(""), "")

    def test_district_of_address(self):
        self.assertEqual(cr.district_of("서울특별시 영등포구 문래동3가 27-1번지 일원", "서울"), "영등포구")
        self.assertEqual(cr.district_of("서울특별시 중구 순화동", "서울"), "중구")
        self.assertEqual(cr.district_of("부산광역시 부산진구 범천동", "부산"), "부산진구")
        self.assertEqual(cr.district_of("대구광역시 군위군 군위읍", "대구"), "군위군")
        self.assertEqual(cr.district_of("서울특별시 구로구 고척동", "서울"), "구로구")
        # 통합특별시의 구는 광주의 구입니다.
        self.assertEqual(cr.district_of("전남광주통합특별시 광산구 하산동 269번지 일원", "광주"), "광산구")
        # 주소가 단지 이름으로 시작해도 찾습니다.
        self.assertEqual(cr.district_of("인천 검단신도시 AB13블록 호반써밋 아라 (인천광역시 검단구 이음4로 101)", "인천"),
                         "검단구")
        self.assertEqual(cr.district_of("대구광역시 달서구 감삼동 599-51 (도로명주소 : 대구광역시 달서구 달구벌대로 1514)",
                                        "대구"), "달서구")

    def test_district_of_address_without_a_district_of_that_city(self):
        self.assertEqual(cr.district_of("세종특별자치시 합강동 40번지 일원", "세종"), "")
        self.assertEqual(cr.district_of("경기도 수원시 영통구 이의동", "경기"), "")
        self.assertEqual(cr.district_of("부산광역시 해운대구 우동", "서울"), "")  # 다른 시의 구는 붙이지 않습니다.
        self.assertEqual(cr.district_of("서울특별시 영등포구문래동", "서울"), "")
        self.assertEqual(cr.district_of("서울특별시", "서울"), "")
        self.assertEqual(cr.district_of("", "서울"), "")

    def test_area_label_adds_the_city_of_a_province_or_the_district_of_a_metro_city(self):
        self.assertEqual(cr.area_label({"SUBSCRPT_AREA_CODE_NM": "경기",
                                        "HSSPLY_ADRES": "경기도 의정부시 의정부동"}), "경기 의정부시")
        self.assertEqual(cr.area_label({"SUBSCRPT_AREA_CODE_NM": "경기"}), "경기")
        self.assertEqual(cr.area_label({"SUBSCRPT_AREA_CODE_NM": "서울",
                                        "HSSPLY_ADRES": "서울특별시 영등포구 문래동"}), "서울 영등포구")
        # 광역시 주소에 "송도 국제도시"처럼 도로 끝나는 말이 있어도 시로 읽지 않습니다.
        self.assertEqual(cr.area_label({"SUBSCRPT_AREA_CODE_NM": "인천",
                                        "HSSPLY_ADRES": "인천광역시 연수구 송도 국제도시 A1블록"}), "인천 연수구")
        self.assertEqual(cr.area_label({"SUBSCRPT_AREA_CODE_NM": "부산",
                                        "HSSPLY_ADRES": "부산광역시 기장군 일광읍"}), "부산 기장군")
        self.assertEqual(cr.area_label({"SUBSCRPT_AREA_CODE_NM": "광주",
                                        "HSSPLY_ADRES": "전남광주통합특별시 북구 용두동 296-1 번지 일원"}), "광주 북구")
        self.assertEqual(cr.area_label({"SUBSCRPT_AREA_CODE_NM": "서울"}), "서울")
        # 세종은 구가 없고, 통합특별시로 온 LH 공고(광주·전남)는 어느 쪽인지 정하지 않습니다.
        self.assertEqual(cr.area_label({"SUBSCRPT_AREA_CODE_NM": "세종",
                                        "HSSPLY_ADRES": "세종특별자치시 합강동 40번지 일원"}), "세종")
        self.assertEqual(cr.area_label({"SUBSCRPT_AREA_CODE_NM": "광주·전남",
                                        "HSSPLY_ADRES": "전남광주통합특별시 광산구 첨단중앙로"}), "광주·전남")
        self.assertEqual(cr.area_label({}), "지역미상")

    def test_regions_in_title(self):
        self.assertEqual(cr.regions_in("경남 김해 행복주택"), {"경남"})
        self.assertEqual(cr.regions_in("경상남도 창원 국민임대"), {"경남"})
        self.assertEqual(cr.regions_in("서울·인천 통합공고"), {"서울", "인천"})
        self.assertEqual(cr.regions_in("전세임대 입주자 모집"), set())


class ParseAreaFilterTest(unittest.TestCase):
    def test_comma_separated_regions(self):
        self.assertEqual(cr.parse_area_filter("서울, 경기,,인천 "), ["서울", "경기", "인천"])

    def test_empty_or_nationwide_means_no_filter(self):
        self.assertEqual(cr.parse_area_filter(""), [])
        self.assertEqual(cr.parse_area_filter("전국"), [])
        self.assertEqual(cr.parse_area_filter("서울,전국"), [])

    def test_full_names_become_short_names(self):
        self.assertEqual(cr.parse_area_filter("서울특별시, 경기도,충청북도,강원특별자치도,서울시"),
                         ["서울", "경기", "충북", "강원", "서울"])
        self.assertTrue(cr.in_area({"SUBSCRPT_AREA_CODE_NM": "경기"}, cr.parse_area_filter("경기도")))

    def test_unknown_names_are_kept_and_reported(self):
        areas = cr.parse_area_filter("서울,서을,성남")
        self.assertEqual(areas, ["서울", "서을", "성남"])
        self.assertEqual(cr.unknown_areas(areas), ["서을", "성남"])
        self.assertEqual(cr.unknown_areas(cr.parse_area_filter("부산광역시,제주도")), [])


class ParseSpecialKindsTest(unittest.TestCase):
    def test_empty_setting_is_the_default_kinds(self):
        for text in ("", " ", " , "):
            with self.subTest(text=text):
                self.assertEqual(cr.parse_special_kinds(text), (("신생아", "신혼"), []))

    def test_kinds_follow_the_fixed_order_whatever_order_they_are_written_in(self):
        self.assertEqual(cr.parse_special_kinds("생애최초, 신혼,신생아"), (("신생아", "신혼", "생애최초"), []))
        self.assertEqual(cr.parse_special_kinds("다자녀"), (("다자녀",), []))
        self.assertEqual(cr.parse_special_kinds(",".join(cr.SPECIAL_KINDS)), (cr.SPECIAL_KINDS, []))

    def test_longer_names_and_repeats_are_understood(self):
        self.assertEqual(cr.parse_special_kinds("신혼부부,노부모부양,다자녀가구,신혼"), (("신혼", "다자녀", "노부모"), []))

    def test_kinds_written_without_commas_are_all_understood(self):
        # 섹션 제목에 나오는 표기(신생아·신혼·생애최초)를 그대로 옮겨 적는 경우입니다.
        for text in ("신생아·신혼·생애최초", "신생아 신혼 생애최초", "생애최초/신혼/신생아"):
            with self.subTest(text=text):
                self.assertEqual(cr.parse_special_kinds(text), (("신생아", "신혼", "생애최초"), []))

    def test_unknown_names_are_reported(self):
        self.assertEqual(cr.parse_special_kinds("신혼,장애인,기관추천"), (("신혼",), ["장애인", "기관추천"]))
        # 알아본 종류가 하나도 없으면 기본값으로 돌아갑니다.
        self.assertEqual(cr.parse_special_kinds("장애인"), (("신생아", "신혼"), ["장애인"]))

    def test_every_kind_has_a_field_in_some_lookup(self):
        fields = {label for _, pairs in cr.MODEL_ENDPOINTS.values() for label, _ in pairs}
        self.assertEqual(fields, set(cr.SPECIAL_KINDS))
        self.assertLessEqual(set(cr.DEFAULT_SPECIAL_KINDS), set(cr.SPECIAL_KINDS))


class InAreaTest(unittest.TestCase):
    def test_regular_region(self):
        self.assertTrue(cr.in_area({"SUBSCRPT_AREA_CODE_NM": "서울"}, ["서울", "경기"]))
        self.assertFalse(cr.in_area({"SUBSCRPT_AREA_CODE_NM": "부산"}, ["서울", "경기"]))
        self.assertFalse(cr.in_area({}, ["서울"]))

    def test_lh_province_matches_short_filter(self):
        row = cr.lh_to_row({"PAN_ID": "1", "CNP_CD_NM": "충청북도", "PAN_NM": "청주 행복주택"})
        self.assertTrue(cr.in_area(row, ["충북"]))

    def test_nationwide_notice_is_judged_by_title(self):
        def nationwide(title):
            return {"SUBSCRPT_AREA_CODE_NM": "전국", "HOUSE_NM": title}

        self.assertFalse(cr.in_area(nationwide("경남 김해 행복주택"), ["서울"]))
        self.assertTrue(cr.in_area(nationwide("경기 화성 행복주택"), ["서울", "경기"]))
        self.assertTrue(cr.in_area(nationwide("전세임대 입주자 모집"), ["서울"]))


class LhResponseTest(unittest.TestCase):
    def test_lh_rows_finds_ds_list(self):
        self.assertEqual(cr.lh_rows([{"dsSch": [{}]}, {"dsList": [1, 2]}]), [1, 2])
        self.assertEqual(cr.lh_rows({"dsList": [3]}), [3])
        self.assertEqual(cr.lh_rows([{"dsSch": [{}]}]), [])
        self.assertEqual(cr.lh_rows([{"dsList": []}]), [])

    def test_lh_dataset_by_name(self):
        body = [{"dsEtcInfo": [{"PAN_DTL_CTS": "x"}]}, {"dsSplScdl": [1]}]
        self.assertEqual(cr.lh_dataset(body, "dsSplScdl"), [1])
        self.assertEqual(cr.lh_dataset(body, "dsMissing"), [])


class LhToRowTest(unittest.TestCase):
    RAW = {
        "PAN_ID": "2015122300012345",
        "CNP_CD_NM": "경기도",
        "PAN_NM": "화성동탄 행복주택",
        "AIS_TP_CD_NM": "행복주택",
        "PAN_NT_ST_DT": "2026.11.03",
        "PAN_DT": "20261101",
        "CLSG_DT": "2026.11.20",
        "DTL_URL": "https://apply.lh.or.kr/notice",
        "UPP_AIS_TP_CD": "06",
    }

    def test_maps_list_row(self):
        row = cr.lh_to_row(self.RAW)
        self.assertEqual(row["_type"], "LH")
        self.assertEqual(row["_id"], "LH:2015122300012345")
        self.assertEqual(row["SUBSCRPT_AREA_CODE_NM"], "경기")
        self.assertEqual(row["HOUSE_DTL_SECD_NM"], "LH 행복주택")
        self.assertEqual(row["RCRIT_PBLANC_DE"], "2026-11-03")
        self.assertEqual(row["_lh_first_posted"], "2026-11-01")
        self.assertEqual(row["_phases"], [("마감", "", "2026-11-20")])
        self.assertEqual(row["_lh_keys"]["PAN_ID"], "2015122300012345")
        self.assertEqual(row["_lh_keys"]["UPP_AIS_TP_CD"], "06")
        self.assertEqual(row["_lh_keys"]["SPL_INF_TP_CD"], "")

    def test_nationwide_notice_takes_the_region_from_its_title(self):
        def region(title, area="전국"):
            return cr.lh_to_row(dict(self.RAW, CNP_CD_NM=area, PAN_NM=title))["SUBSCRPT_AREA_CODE_NM"]

        self.assertEqual(region("[서울지역본부] 고령자 매입임대주택 예비입주자 모집공고"), "서울")
        self.assertEqual(region("장애인 자립특화형 주택 여기가 입주자 모집공고(경기도 김포시)"), "경기")
        self.assertEqual(region("경남 거창군 신원면 다자녀 매입임대주택 예비입주자 모집공고"), "경남")
        # 시·도가 둘이면 REGION_NAMES 순서로 잇습니다.
        self.assertEqual(region("[광주전남지역본부] 고령자 매입임대주택 예비입주자 모집"), "광주·전남")
        # 제목에 시·도가 없으면 정말 전국 공고로 봅니다.
        self.assertEqual(region("청년 매입임대주택 예비입주자 모집공고"), "전국")
        # 지역이 이미 있으면 제목을 보지 않습니다.
        self.assertEqual(region("[서울지역본부] 고령자 매입임대주택", area="경기도"), "경기")

    def test_nationwide_notice_with_a_region_in_its_title_follows_the_area_filter(self):
        seoul = cr.lh_to_row(dict(self.RAW, CNP_CD_NM="전국", PAN_NM="[서울지역본부] 일반 매입임대주택"))
        both = cr.lh_to_row(dict(self.RAW, CNP_CD_NM="전국", PAN_NM="[광주전남지역본부] 고령자 매입임대주택"))
        plain = cr.lh_to_row(dict(self.RAW, CNP_CD_NM="전국", PAN_NM="청년 매입임대주택"))
        self.assertTrue(cr.in_area(seoul, ["서울", "경기"]))
        self.assertFalse(cr.in_area(seoul, ["부산"]))
        self.assertTrue(cr.in_area(both, ["전남"]))
        self.assertTrue(cr.in_area(both, ["광주"]))
        self.assertFalse(cr.in_area(both, ["서울"]))
        self.assertTrue(cr.in_area(plain, ["부산"]))
        self.assertEqual(cr.format_line(seoul).splitlines()[1], "   서울 · LH 행복주택")

    def test_region_ending_in_oe_adds_the_other_regions_from_the_title(self):
        def region(area, title):
            return cr.lh_to_row(dict(self.RAW, CNP_CD_NM=area, PAN_NM=title))["SUBSCRPT_AREA_CODE_NM"]

        self.assertEqual(region("대구광역시 외", "2026년 2차 대구경북지역 든든전세주택 입주자 모집공고"), "대구·경북")
        self.assertEqual(region("대전광역시 외", "[대전충남] 2026년 12월 청년 매입임대주택 예비입주자 모집공고"), "대전·충남")
        # 제목에 첫 지역이 없어도 첫 지역은 남깁니다.
        self.assertEqual(region("대구광역시 외", "경북 경산 국민임대주택 입주자 모집"), "대구·경북")
        # 제목에 다른 시·도가 없으면 어디인지 모르므로 "외"를 그대로 둡니다.
        self.assertEqual(region("인천광역시 외", "[인천지역본부] 일반 매입임대주택 입주자 모집 공고(인천,부천)"), "인천 외")
        self.assertEqual(region("대구광역시 외", "대구신서13,14, 경산삼주봉황1,2 국민임대주택"), "대구 외")
        # 알아보지 못한 지역 이름은 제목의 시·도와 섞지 않습니다.
        self.assertEqual(region("어디광역시 외", "[대전충남] 청년 매입임대주택"), "어디 외")
        # "외"가 없으면 제목을 보지 않습니다.
        self.assertEqual(region("대구광역시", "2026년 2차 대구경북지역 든든전세주택"), "대구")

    def test_region_ending_in_oe_follows_the_area_filter_for_every_region_it_names(self):
        both = cr.lh_to_row(dict(self.RAW, CNP_CD_NM="대구광역시 외", PAN_NM="2026년 2차 대구경북지역 든든전세주택"))
        first_only = cr.lh_to_row(dict(self.RAW, CNP_CD_NM="인천광역시 외", PAN_NM="일반 매입임대주택(인천,부천)"))
        self.assertTrue(cr.in_area(both, ["경북"]))
        self.assertTrue(cr.in_area(both, ["대구"]))
        self.assertFalse(cr.in_area(both, ["서울"]))
        self.assertTrue(cr.in_area(first_only, ["인천"]))
        self.assertFalse(cr.in_area(first_only, ["경기"]))
        self.assertEqual(cr.format_line(both).splitlines()[1], "   대구·경북 · LH 행복주택")

    def test_merged_city_is_shown_as_its_regions_and_passes_the_filter_for_each(self):
        row = cr.lh_to_row(dict(self.RAW, CNP_CD_NM="전남광주통합특별시", PAN_NM="고흥도양 통합공공임대"))
        self.assertEqual(row["SUBSCRPT_AREA_CODE_NM"], "광주·전남")
        self.assertEqual(cr.format_line(row).splitlines()[1], "   광주·전남 · LH 행복주택")
        self.assertTrue(cr.in_area(row, ["전남"]))
        self.assertTrue(cr.in_area(row, ["광주"]))
        self.assertFalse(cr.in_area(row, ["서울", "경기"]))

    def test_without_closing_date_or_kind(self):
        raw = {k: v for k, v in self.RAW.items() if k not in ("CLSG_DT", "AIS_TP_CD_NM")}
        row = cr.lh_to_row(raw)
        self.assertEqual(row["_phases"], [])
        self.assertEqual(row["HOUSE_DTL_SECD_NM"], "LH")


class FetchLhTest(unittest.TestCase):
    @staticmethod
    def raw(pan_id, name, kind):
        return {"PAN_ID": pan_id, "PAN_NM": name, "AIS_TP_CD_NM": kind, "CNP_CD_NM": "경기도",
                "PAN_NT_ST_DT": "2026.11.10", "PAN_DT": "20261110"}

    def fetch(self, by_category):
        def fake(url, params):
            return [{"dsSch": [{}]}, {"dsList": by_category.get(params["UPP_AIS_TP_CD"], [])}]

        with mock.patch.object(cr, "http_get_json", side_effect=fake):
            return [r["HOUSE_NM"] for r in cr.fetch_lh("KEY", TODAY)]

    def test_officetels_named_only_in_the_title_are_dropped(self):
        names = self.fetch({"05": [
            self.raw("1", "화성동탄2 C-27블록 오피스텔 분양광고", "분양주택"),
            self.raw("2", "[정정공고]아산배방LH4단지 오피스텔(공공분양) 잔여세대 선착순 동호지정 공고", "분양주택"),
            self.raw("3", "수원당수 B-3블록 공공분양주택 입주자모집공고", "분양주택"),
        ]})

        self.assertEqual(names, ["수원당수 B-3블록 공공분양주택 입주자모집공고"])

    def test_non_housing_types_are_still_dropped(self):
        names = self.fetch({"06": [
            self.raw("1", "화성동탄 가정어린이집 임대운영자 모집", "가정어린이집"),
            self.raw("2", "화성동탄 행복주택 입주자 모집", "행복주택"),
        ]})

        self.assertEqual(names, ["화성동탄 행복주택 입주자 모집"])

    def test_officetels_come_back_when_the_exclude_list_is_emptied(self):
        with mock.patch.object(cr, "EXCLUDE_HOUSE_TYPES", ()):
            names = self.fetch({"05": [self.raw("1", "화성동탄2 C-27블록 오피스텔 분양광고", "분양주택")]})

        self.assertEqual(names, ["화성동탄2 C-27블록 오피스텔 분양광고"])


class DropReplacedLhTest(unittest.TestCase):
    def lh(self, pan_id, name, posted, first="20261207", region="경기도", kind="행복주택"):
        return cr.lh_to_row({"PAN_ID": pan_id, "PAN_NM": name, "PAN_NT_ST_DT": posted, "PAN_DT": first,
                             "CNP_CD_NM": region, "AIS_TP_CD_NM": kind})

    def kept(self, *rows):
        return [r["_id"] for r in cr.drop_replaced_lh(list(rows))]

    def test_only_the_correction_is_kept(self):
        original = self.lh("21172", "20261207_부천시 행복주택 예비입주자 모집공고", "2026.12.07")
        correction = self.lh("21191", "[정정공고]20261207_부천시 행복주택 예비입주자 모집공고", "2026.12.10")
        self.assertEqual(self.kept(original, correction), ["LH:21191"])
        self.assertEqual(self.kept(correction, original), ["LH:21191"])

    def test_only_the_latest_of_several_corrections_is_kept(self):
        rows = [self.lh("1", "화성동탄 행복주택", "2026.12.07"),
                self.lh("2", "[정정공고]화성동탄 행복주택", "2026.12.10"),
                self.lh("3", "[정정공고] 화성동탄  행복주택", "2026.12.15")]
        self.assertEqual(self.kept(*rows), ["LH:3"])

    def test_corrections_posted_the_same_day_keep_the_higher_notice_number(self):
        rows = [self.lh("2", "[정정공고]화성동탄 행복주택", "2026.12.10"),
                self.lh("3", "[정정공고]화성동탄 행복주택", "2026.12.10"),
                self.lh("1", "화성동탄 행복주택", "2026.12.07")]
        self.assertEqual(self.kept(*rows), ["LH:3"])

    def test_same_name_announced_on_another_day_is_another_notice(self):
        # 같은 단지를 몇 달 뒤 다시 모집하면 이름은 같고 최초 공고일이 다릅니다.
        earlier = self.lh("20985", "[정정공고]정읍수성1 영구임대주택 모집공고", "2026.10.28", first="20260720")
        later = self.lh("21170", "정읍수성1 영구임대주택 모집공고", "2026.12.18", first="20261218")
        self.assertEqual(self.kept(earlier, later), ["LH:20985", "LH:21170"])

    def test_same_name_without_a_correction_is_left_alone(self):
        rows = [self.lh("1", "일반 매입임대주택 예비입주자 모집공고", "2026.12.07"),
                self.lh("2", "일반 매입임대주택 예비입주자 모집공고", "2026.12.07")]
        self.assertEqual(self.kept(*rows), ["LH:1", "LH:2"])

    def test_an_original_posted_after_the_correction_is_left_alone(self):
        rows = [self.lh("1", "[정정공고]화성동탄 행복주택", "2026.12.07"),
                self.lh("2", "화성동탄 행복주택", "2026.12.10")]
        self.assertEqual(self.kept(*rows), ["LH:1", "LH:2"])

    def test_another_office_region_or_kind_is_another_notice(self):
        correction = self.lh("9", "[정정공고][경기북부] 청년 매입임대주택 예비입주자 모집공고", "2026.12.10")
        rows = [self.lh("1", "[경기북부] 청년 매입임대주택 예비입주자 모집공고", "2026.12.07"),
                self.lh("2", "[경기남부] 청년 매입임대주택 예비입주자 모집공고", "2026.12.07"),
                self.lh("3", "[경기북부] 청년 매입임대주택 예비입주자 모집공고", "2026.12.07", region="서울특별시"),
                self.lh("4", "[경기북부] 청년 매입임대주택 예비입주자 모집공고", "2026.12.07", kind="매입임대"),
                correction]
        self.assertEqual(self.kept(*rows), ["LH:2", "LH:3", "LH:4", "LH:9"])

    def test_without_the_first_announcement_day_nothing_is_dropped(self):
        rows = [self.lh("1", "화성동탄 행복주택", "2026.12.07", first=""),
                self.lh("2", "[정정공고]화성동탄 행복주택", "2026.12.10", first="")]
        self.assertEqual(self.kept(*rows), ["LH:1", "LH:2"])

    def test_other_sources_are_left_alone(self):
        apt = {"_type": "APT", "_id": "APT:1", "HOUSE_NM": "화성동탄 행복주택"}
        sh = {"_type": "SH", "_id": "SH:1:1", "HOUSE_NM": "[정정공고]화성동탄 행복주택"}
        rows = [apt, self.lh("1", "화성동탄 행복주택", "2026.12.07"), sh,
                self.lh("2", "[정정공고]화성동탄 행복주택", "2026.12.10")]
        self.assertEqual(self.kept(*rows), ["APT:1", "SH:1:1", "LH:2"])


class LhScheduleTest(unittest.TestCase):
    def test_phase_label(self):
        self.assertEqual(cr.lh_phase_label("신혼부부 특별공급"), "특공")
        self.assertEqual(cr.lh_phase_label("기관추천"), "특공")
        self.assertEqual(cr.lh_phase_label("협의양도인"), "특공")
        self.assertEqual(cr.lh_phase_label("일반공급 1순위"), "일반")
        self.assertEqual(cr.lh_phase_label("우선공급"), "일반")
        self.assertEqual(cr.lh_phase_label(""), "접수")
        self.assertEqual(cr.lh_phase_label("청약접수"), "청약접수")

    def test_schedule_groups_targets_and_detects_family_quota(self):
        rows = [
            {"HS_SBSC_ACP_TRG_CD_NM": "신생아 특별공급",
             "ACP_DTTM": "2026.11.10 10:00 ~ 2026.11.11 17:00"},
            {"HS_SBSC_ACP_TRG_CD_NM": " 신혼부부 특별공급 ",
             "ACP_DTTM": "2026.11.10 10:00 ~ 2026.11.12 17:00"},
            {"HS_SBSC_ACP_TRG_CD_NM": "일반공급 1순위",
             "ACP_DTTM": "2026.11.13 10:00 ~ 2026.11.13 17:00"},
            {"HS_SBSC_ACP_TRG_CD_NM": "서류제출", "ACP_DTTM": ""},
        ]
        steps, family = cr.lh_schedule(rows)
        self.assertEqual(steps, [("특공", "2026-11-10", "2026-11-12"),
                                 ("일반", "2026-11-13", "2026-11-13")])
        self.assertEqual(family, {"신생아": None, "신혼": None})

    def test_schedule_detects_only_the_special_supply_kinds_asked_for(self):
        rows = [{"HS_SBSC_ACP_TRG_CD_NM": target, "ACP_DTTM": "2026.11.10 10:00 ~ 2026.11.11 17:00"}
                for target in ("노부모부양 특별공급", "생애최초 특별공급", "신혼부부 특별공급", "다자녀가구 특별공급")]
        self.assertEqual(cr.lh_schedule(rows)[1], {"신혼": None})
        self.assertEqual(cr.lh_schedule(rows, ("생애최초", "다자녀", "노부모", "청년"))[1],
                         {"생애최초": None, "다자녀": None, "노부모": None})
        self.assertEqual(cr.lh_schedule(rows, ("신생아",))[1], {})

    def test_negotiated_transferor_joins_the_special_supply_phase(self):
        rows = [
            {"HS_SBSC_ACP_TRG_CD_NM": "신혼부부특별", "ACP_DTTM": "2026.12.15 10:00 ~ 2026.12.16 17:00"},
            {"HS_SBSC_ACP_TRG_CD_NM": "협의양도인", "ACP_DTTM": "2026.12.15 10:00 ~ 2026.12.16 17:00"},
            {"HS_SBSC_ACP_TRG_CD_NM": "일반공급(우선)", "ACP_DTTM": "2026.12.17 10:00 ~ 2026.12.18 17:00"},
        ]
        steps, _ = cr.lh_schedule(rows)
        self.assertEqual(steps, [("특공", "2026-12-15", "2026-12-16"),
                                 ("일반", "2026-12-17", "2026-12-18")])


class MergeLhTest(unittest.TestCase):
    def test_lh_duplicate_of_applyhome_is_dropped_and_latest_schedule_used(self):
        apt = {"_type": "APT", "_id": "APT:2026000001:1", "HOUSE_MANAGE_NO": "2026000001"}
        lh_old = {"_type": "LH", "_id": "LH:1", "HOUSE_MANAGE_NO": "2026000001",
                  "RCRIT_PBLANC_DE": "2026-11-01",
                  "_lh_steps": [("특공", "2026-11-10", "2026-11-10")]}
        lh_new = {"_type": "LH", "_id": "LH:2", "HOUSE_MANAGE_NO": "2026000001",
                  "RCRIT_PBLANC_DE": "2026-11-05",
                  "_lh_steps": [("특공", "2026-11-12", "2026-11-12")]}
        lh_only = {"_type": "LH", "_id": "LH:3", "HOUSE_MANAGE_NO": "2026999999",
                   "RCRIT_PBLANC_DE": "2026-11-05",
                   "_lh_steps": [("일반", "2026-11-20", "2026-11-21")]}
        lh_plain = {"_type": "LH", "_id": "LH:4", "RCRIT_PBLANC_DE": "2026-11-05"}

        result = cr.merge_lh_into_applyhome([lh_new, apt, lh_old, lh_only, lh_plain])

        self.assertEqual([r["_id"] for r in result], ["APT:2026000001:1", "LH:3", "LH:4"])
        self.assertEqual(apt["_phases"], [("특공", "2026-11-12", "2026-11-12")])

    STEPS = [("특공", "2026-12-15", "2026-12-16"), ("일반", "2026-12-17", "2026-12-18")]

    def applyhome(self, no="2026000621", **changes):
        row = {"_type": "APT", "_id": "APT:{}:1".format(no), "HOUSE_MANAGE_NO": no,
               "SUBSCRPT_AREA_CODE_NM": "경기", "BSNS_MBY_NM": "한국토지주택공사 경기북부지역본부",
               "PRZWNER_PRESNATN_DE": "2027-01-06", "TOT_SUPLY_HSHLDCO": 354}
        row.update(changes)
        return row

    def lh_without_house_no(self, **changes):
        row = {"_type": "LH", "_id": "LH:9", "SUBSCRPT_AREA_CODE_NM": "경기", "RCRIT_PBLANC_DE": "2026-12-04",
               "_lh_steps": self.STEPS, "_lh_match": ("2027-01-06", 354)}
        row.update(changes)
        return row

    def test_lh_without_house_no_is_matched_by_region_announcement_day_and_households(self):
        apt, lh = self.applyhome(), self.lh_without_house_no()

        result = cr.merge_lh_into_applyhome([apt, lh])

        self.assertEqual([r["_id"] for r in result], ["APT:2026000621:1"])
        self.assertEqual(apt["_phases"], self.STEPS)

    def test_lh_without_house_no_stays_separate_unless_everything_matches(self):
        for label, apt in (
                ("세대수가 다름", self.applyhome(TOT_SUPLY_HSHLDCO=544)),
                ("발표일이 다름", self.applyhome(PRZWNER_PRESNATN_DE="2027-01-05")),
                ("지역이 다름", self.applyhome(SUBSCRPT_AREA_CODE_NM="인천")),
                ("사업주체가 LH가 아님", self.applyhome(BSNS_MBY_NM="한신공영(주)")),
        ):
            with self.subTest(label):
                result = cr.merge_lh_into_applyhome([apt, self.lh_without_house_no()])
                self.assertEqual([r["_id"] for r in result], ["APT:2026000621:1", "LH:9"])
                self.assertNotIn("_phases", apt)

    def test_lh_without_house_no_stays_separate_when_two_applyhome_notices_match(self):
        first, second = self.applyhome(), self.applyhome(no="2026000622")

        result = cr.merge_lh_into_applyhome([first, second, self.lh_without_house_no()])

        self.assertEqual(len(result), 3)
        self.assertNotIn("_phases", first)
        self.assertNotIn("_phases", second)

    # 고양창릉 S-2: LH는 1,057세대 한 공고, 청약홈은 공공분양 773세대와 지분적립형 284세대 두 공고입니다.
    SITE = {"HSSPLY_ADRES": "경기도 고양시 덕양구 도내동 일원 고양창릉 공공주택지구내 S-2블록",
            "RCRIT_PBLANC_DE": "2026-12-30"}

    def split_notices(self, **changes):
        sale = self.applyhome(no="2026000656", PRZWNER_PRESNATN_DE="2027-02-17", TOT_SUPLY_HSHLDCO=773, **self.SITE)
        shared = self.applyhome(no="2026000655", PRZWNER_PRESNATN_DE="2027-02-18", TOT_SUPLY_HSHLDCO=284, **self.SITE)
        shared.update(changes)
        return sale, shared, self.lh_without_house_no(_lh_match=("2027-02-17", 1057))

    def test_lh_notice_split_on_applyhome_goes_to_the_one_with_its_announcement_day(self):
        sale, shared, lh = self.split_notices()

        result = cr.merge_lh_into_applyhome([sale, shared, lh])

        self.assertEqual([r["_id"] for r in result], ["APT:2026000656:1", "APT:2026000655:1"])
        self.assertEqual(sale["_phases"], self.STEPS)
        self.assertNotIn("_phases", shared)  # 발표일이 다른 공고는 청약홈 일정을 그대로 씁니다.

    def test_split_notices_stay_separate_unless_they_add_up_to_the_lh_notice(self):
        for label, changes in (
                ("세대수 합이 다름", {"TOT_SUPLY_HSHLDCO": 285}),
                ("공급 주소가 다름", {"HSSPLY_ADRES": "경기도 고양시 덕양구 도내동 일원 고양창릉 공공주택지구내 S-3블록"}),
                ("공고일이 다름", {"RCRIT_PBLANC_DE": "2026-12-29"}),
                ("사업주체가 LH가 아님", {"BSNS_MBY_NM": "한신공영(주)"}),
                ("발표일까지 같아 어느 쪽인지 모름", {"PRZWNER_PRESNATN_DE": "2027-02-17"}),
        ):
            with self.subTest(label):
                sale, shared, lh = self.split_notices(**changes)
                self.assertEqual(len(cr.merge_lh_into_applyhome([sale, shared, lh])), 3)
                self.assertNotIn("_phases", sale)
                self.assertNotIn("_phases", shared)

    def test_notices_without_an_address_are_not_added_up(self):
        sale, shared, lh = self.split_notices(HSSPLY_ADRES="")
        sale["HSSPLY_ADRES"] = ""

        self.assertEqual(len(cr.merge_lh_into_applyhome([sale, shared, lh])), 3)

    def test_lh_without_match_values_is_left_alone(self):
        lh = self.lh_without_house_no()
        del lh["_lh_match"]

        result = cr.merge_lh_into_applyhome([self.applyhome(), lh])

        self.assertEqual(len(result), 2)


class AttachLhSchedulesTest(unittest.TestCase):
    SCHEDULE = [{"HS_SBSC_ACP_TRG_CD_NM": "신혼부부특별", "ACP_DTTM": "2026.12.15 10:00 ~ 2026.12.16 17:00",
                 "PZWR_ANC_DT": "20270106"}]

    def attach(self, schedule, complexes, notice="", area="경기"):
        row = {"_type": "LH", "_lh_keys": {}, "SUBSCRPT_AREA_CODE_NM": area}
        body = [{"dsSplScdl": schedule}, {"dsSbd": complexes}, {"dsEtcInfo": [{"PAN_DTL_CTS": notice}]}]
        with mock.patch.object(cr, "http_get_json", return_value=body):
            self.assertEqual(cr.attach_lh_schedules("KEY", [row]), 0)
        return row

    def test_keeps_announcement_day_and_households_to_match_applyhome(self):
        row = self.attach(self.SCHEDULE, [{"SUM_TOT_HSH_CNT": "354"}])
        self.assertEqual(row["_lh_match"], ("2027-01-06", 354))
        self.assertNotIn("HOUSE_MANAGE_NO", row)

    def test_house_no_in_the_notice_is_still_read(self):
        row = self.attach(self.SCHEDULE, [{"SUM_TOT_HSH_CNT": "354"}], "주택관리번호 : 2026000611")
        self.assertEqual(row["HOUSE_MANAGE_NO"], "2026000611")

    def test_no_match_values_when_complexes_or_announcement_days_differ(self):
        two_complexes = [{"SUM_TOT_HSH_CNT": "354"}, {"SUM_TOT_HSH_CNT": "544"}]
        two_days = self.SCHEDULE + [dict(self.SCHEDULE[0], PZWR_ANC_DT="20270105")]
        self.assertNotIn("_lh_match", self.attach(self.SCHEDULE, two_complexes))
        self.assertNotIn("_lh_match", self.attach(two_days, [{"SUM_TOT_HSH_CNT": "354"}]))
        self.assertNotIn("_lh_match", self.attach(self.SCHEDULE, [{}]))

    def test_complex_address_gives_the_city_or_district_of_a_notice(self):
        def label(complexes, area="경기"):
            return cr.area_label(self.attach(self.SCHEDULE, complexes, area=area))
        gunpo = {"LGDN_ADR": "경기도 군포시 번영로 353(산본동,가야(주공)아파트)"}
        self.assertEqual(label([gunpo]), "경기 군포시")
        # 분양주택은 주소가 다른 항목(LCT_ARA_ADR)으로 옵니다.
        self.assertEqual(label([{"LCT_ARA_ADR": "경기도 수원시 권선구 당수동", "SUM_TOT_HSH_CNT": "394"}]), "경기 수원시")
        self.assertEqual(label([{"LGDN_ADR": "강원특별자치도 인제군 북면 금강로25번길 37"}], "강원"), "강원 인제군")
        # 단지가 여럿이어도 모두 같은 시·군이면 붙입니다.
        self.assertEqual(label([gunpo, {"LGDN_ADR": "경기도 군포시 곡란로 26(산본동,매화아파트)"}]), "경기 군포시")
        # 서울·광역시는 구·군을 붙입니다.
        nowon = {"LGDN_ADR": "서울특별시 노원구 공릉로51길 20(공릉동)"}
        self.assertEqual(label([nowon], "서울"), "서울 노원구")
        self.assertEqual(label([nowon, {"LGDN_ADR": "서울특별시 노원구 동일로 1229(공릉동)"}], "서울"), "서울 노원구")
        self.assertEqual(label([{"LCT_ARA_ADR": "인천광역시 계양구 동양동"}], "인천"), "인천 계양구")

    def test_no_city_when_complexes_are_in_different_cities_or_have_no_address(self):
        gumi = {"LGDN_ADR": "경상북도 구미시 박정희로 491(송정동)"}
        gimcheon = {"LGDN_ADR": "경상북도 김천시 평화길 134(평화동,LH김천평화 행복주택)"}
        for complexes in ([gumi, gimcheon], [gumi, {}], [{}], []):  # 매입임대는 단지 정보가 없습니다.
            with self.subTest(complexes=complexes):
                row = self.attach(self.SCHEDULE, complexes, area="경북")
                self.assertNotIn("HSSPLY_ADRES", row)
                self.assertEqual(cr.area_label(row), "경북")

    def test_no_district_when_complexes_are_in_different_districts_or_the_region_is_merged(self):
        nowon = {"LGDN_ADR": "서울특별시 노원구 공릉로51길 20(공릉동)"}
        gangnam = {"LGDN_ADR": "서울특별시 강남구 자곡로 100(자곡동)"}
        gwangsan = {"LGDN_ADR": "전남광주통합특별시 광산구 무진대로 246-7(우산동)"}
        cases = (("서울", [nowon, gangnam]), ("서울", [nowon, {}]), ("서울", []),
                 ("광주·전남", [gwangsan]), ("세종", [{"LGDN_ADR": "세종특별자치시 산울동"}]))
        for area, complexes in cases:
            with self.subTest(area=area, complexes=complexes):
                row = self.attach(self.SCHEDULE, complexes, area=area)
                self.assertNotIn("HSSPLY_ADRES", row)
                self.assertEqual(cr.area_label(row), area)


class ParseShBoardTest(unittest.TestCase):
    @staticmethod
    def tr(seq, title, posted):
        return ('<tr><td>{0}</td><td class="txtL"><a href="#" '
                'onclick="getDetailView(\'{0}\');return false;">{1}</a></td>'
                '<td>{2}</td></tr>').format(seq, title, posted)

    def test_keeps_only_recruitment_notices(self):
        page = "<table><thead><tr><th>번호</th></tr></thead><tbody>{}</tbody></table>".format("".join([
            self.tr("301", "고덕강일 3단지   <b>입주자</b> 모집 공고", "2026-11-03"),
            self.tr("302", "고덕강일 3단지 입주자 모집 당첨자 발표", "2026-11-04"),
            self.tr("303", "임대료 납부 안내", "2026-11-05"),
            self.tr("304", "&lt;재공고&gt; 행복주택 입주자 모집", "2026-11-06"),
            self.tr("305", '\r\n\t<span class="icoNew">NEW</span>\r\n\t신림4호점 입주자 모집 공고\r\n', "2026-11-20"),
        ]))

        rows = cr.parse_sh_board(page, "1", "SH 분양")

        self.assertEqual([r["_id"] for r in rows], ["SH:1:301", "SH:1:304", "SH:1:305"])
        self.assertEqual(rows[0]["HOUSE_NM"], "고덕강일 3단지 입주자 모집 공고")
        self.assertEqual(rows[1]["HOUSE_NM"], "<재공고> 행복주택 입주자 모집")
        self.assertEqual(rows[2]["HOUSE_NM"], "신림4호점 입주자 모집 공고")
        self.assertEqual(rows[0]["RCRIT_PBLANC_DE"], "2026-11-03")
        self.assertEqual(rows[0]["SUBSCRPT_AREA_CODE_NM"], "서울")
        query = urllib.parse.parse_qs(urllib.parse.urlparse(rows[0]["PBLANC_URL"]).query)
        self.assertEqual(query, {"multi_itm_seq": ["1"], "seq": ["301"]})

    def test_changed_page_structure_raises(self):
        with self.assertRaises(ValueError):
            cr.parse_sh_board("<table><tbody></tbody></table>", "1", "SH 분양")


class SeenTest(unittest.TestCase):
    def test_is_new_on_first_run_uses_yesterday_and_today(self):
        self.assertTrue(cr.is_new({"_id": "A", "RCRIT_PBLANC_DE": "2026-11-12"}, TODAY, None))
        self.assertFalse(cr.is_new({"_id": "A", "RCRIT_PBLANC_DE": "2026-11-11"}, TODAY, None))

    def test_is_new_with_history_means_unseen_and_recent(self):
        seen = {"A": "2026-11-01"}
        self.assertFalse(cr.is_new({"_id": "A", "RCRIT_PBLANC_DE": "2026-11-12"}, TODAY, seen))
        self.assertTrue(cr.is_new({"_id": "B", "RCRIT_PBLANC_DE": "2026-11-01"}, TODAY, seen))
        self.assertFalse(cr.is_new({"_id": "C", "RCRIT_PBLANC_DE": "2026-10-20"}, TODAY, seen))

    def test_save_and_load_round_trip_prunes_old_records(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".state" / "seen.json"
            with mock.patch.object(cr, "SEEN_PATH", path):
                self.assertIsNone(cr.load_seen())
                cr.save_seen({"old": "2026-01-01", "keep": "2026-11-01"},
                             [{"_id": "keep"}, {"_id": "new"}], TODAY)
                self.assertEqual(cr.load_seen(), {"keep": "2026-11-01", "new": "2026-11-13"})
                path.write_text("{broken", encoding="utf-8")
                self.assertIsNone(cr.load_seen())


class PhasesTest(unittest.TestCase):
    def test_closed_means_every_phase_ended_before_today(self):
        def row(*spans):
            return {"_phases": [("접수", begin, end) for begin, end in spans]}
        today = TODAY.isoformat()
        self.assertTrue(cr.closed(row(("2026-11-10", "2026-11-12")), today))
        self.assertTrue(cr.closed(row(("", "2026-09-30")), today))
        self.assertTrue(cr.closed(row(("2026-11-12", "")), today))
        self.assertFalse(cr.closed(row(("2026-11-10", "2026-11-13")), today))
        self.assertFalse(cr.closed(row(("2026-11-10", "2026-11-12"), ("2026-11-16", "2026-11-16")), today))
        # 접수 일정을 모르는 공고(SH)는 끝났다고 보지 않습니다.
        self.assertFalse(cr.closed(row(), today))

    def test_explicit_phases_win(self):
        steps = [("마감", "", "2026-11-20")]
        self.assertIs(cr.phases({"_phases": steps}), steps)

    def test_applyhome_fields_grouped_by_phase(self):
        row = {
            "SPSPLY_RCEPT_BGNDE": "2026-11-10", "SPSPLY_RCEPT_ENDDE": "2026-11-10",
            "GNRL_RNK1_CRSPAREA_RCPTDE": "2026-11-11", "GNRL_RNK1_CRSPAREA_ENDDE": "2026-11-11",
            "GNRL_RNK1_ETC_AREA_RCPTDE": "2026-11-12", "GNRL_RNK1_ETC_AREA_ENDDE": "2026-11-12",
            "GNRL_RCEPT_BGNDE": "2026-11-14",
        }
        self.assertEqual(cr.phases(row), [("특공", "2026-11-10", "2026-11-10"),
                                          ("1순위", "2026-11-11", "2026-11-12"),
                                          ("일반", "2026-11-14", "2026-11-14")])

    def test_fallback_and_empty(self):
        self.assertEqual(cr.phases({"RCEPT_BGNDE": "2026-11-14", "RCEPT_ENDDE": "2026-11-16"}),
                         [("접수", "2026-11-14", "2026-11-16")])
        self.assertEqual(cr.phases({"SUBSCRPT_RCEPT_ENDDE": "2026-11-16"}),
                         [("접수", "", "2026-11-16")])
        self.assertEqual(cr.phases({}), [])

    def test_last_date_and_sort_key(self):
        row = {"SUBSCRPT_AREA_CODE_NM": "서울",
               "_phases": [("특공", "2026-11-10", "2026-11-10"), ("마감", "", "2026-11-20")]}
        self.assertEqual(cr.last_date(row), "2026-11-20")
        self.assertEqual(cr.sort_key(row), (2, "서울", "2026-11-10"))
        self.assertEqual(cr.last_date({"_phases": []}), "")

    def test_sort_puts_apt_first_then_leftover_units_then_the_rest(self):
        def row(kind, area):
            return {"_type": kind, "SUBSCRPT_AREA_CODE_NM": area, "_phases": [("접수", "2026-11-20", "2026-11-20")]}
        rows = [row("SH", "서울"), row("임의공급", "경기"), row("LH", "경기"), row("APT", "서울"),
                row("무순위·잔여", "인천"), row("APT", "경기"), row("공공지원 민간임대", "서울")]
        self.assertEqual([(r["_type"], r["SUBSCRPT_AREA_CODE_NM"]) for r in sorted(rows, key=cr.sort_key)], [
            ("APT", "경기"), ("APT", "서울"), ("임의공급", "경기"), ("무순위·잔여", "인천"),
            ("LH", "경기"), ("SH", "서울"), ("공공지원 민간임대", "서울")])


class FormatTest(unittest.TestCase):
    def test_family_quota(self):
        self.assertFalse(cr.has_family_quota({}))
        self.assertFalse(cr.has_family_quota({"_special": {"신생아": 0, "신혼": 0}}))
        self.assertTrue(cr.has_family_quota({"_special": {"신생아": 0, "신혼": 3}}))
        self.assertTrue(cr.has_family_quota({"_special": {"신생아": None}}))
        self.assertEqual(cr.format_family("신혼", None), "신혼 특공")
        self.assertEqual(cr.format_family("신생아", 52), "신생아 52")
        self.assertEqual(cr.format_family("신혼", 1200), "신혼 1,200")

    def test_house_type(self):
        self.assertEqual(cr.house_type({"_type": "APT", "HOUSE_SECD_NM": "APT",
                                        "HOUSE_DTL_SECD_NM": "민영"}), "민영")
        self.assertEqual(cr.house_type({"_type": "APT", "HOUSE_SECD_NM": "신혼희망타운",
                                        "HOUSE_DTL_SECD_NM": "국민"}), "신혼희망타운 국민")
        self.assertEqual(cr.house_type({"_type": "APT"}), "APT")
        self.assertEqual(cr.house_type({"_type": "오피스텔 등",
                                        "HOUSE_DTL_SECD_NM": "도시형생활주택"}), "도시형생활주택")
        self.assertEqual(cr.house_type({"_type": "공공지원 민간임대",
                                        "HOUSE_DETAIL_SECD_NM": "공공지원민간임대"}), "공공지원민간임대")
        self.assertEqual(cr.house_type({"_type": "SH"}), "SH")

    def test_short_date_adds_the_weekday(self):
        self.assertEqual(cr.short_date("2026-11-13"), "11/13(금)")
        self.assertEqual(cr.short_date("2027-01-03"), "1/3(일)")
        self.assertEqual(cr.short_date("2026-11-13", weekday=False), "11/13")
        # 날짜로 읽히지 않는 값은 요일 없이 그대로 둡니다.
        self.assertEqual(cr.short_date("2026-02-30"), "02-30")
        self.assertEqual(cr.short_date("2026-11-05 10:00"), "11-05 10:00")

    def test_format_phase(self):
        self.assertEqual(cr.format_phase("특공", "2026-11-10", "2026-11-10"), "특공 11/10(화)")
        self.assertEqual(cr.format_phase("1순위", "2026-11-11", "2026-11-12"), "1순위 11/11(수)~11/12(목)")
        self.assertEqual(cr.format_phase("1순위", "2026-11-11", "2026-11-12", weekday=False), "1순위 11/11~11/12")
        self.assertEqual(cr.format_phase("마감", "", "2026-11-20"), "마감 11/20(금)")
        self.assertEqual(cr.format_phase("접수", "2026-11-14", ""), "접수 11/14(토)")

    def test_clean_title_drops_noise_and_cuts_long_names(self):
        self.assertEqual(cr.clean_title("[정정공고]경기남부권(안성 동인힐타운) 다세대주택 공가세대 일반매각 "
                                        "공고(무순위, 무주택세대구성원)"),
                         "경기남부권(안성 동인힐타운) 다세대주택 공가세대 일반매각")
        self.assertEqual(cr.clean_title("수원당수 1, 2단지 행복주택 입주자격완화 동호지정 입주자 모집"
                                        "[선계약/후검증]('26.11.18.)"),
                         "수원당수 1, 2단지 행복주택 입주자격완화 동호지정")
        self.assertEqual(cr.clean_title("2026년 마포구 신혼부부,청년(수요자맞춤형)주택 잔여세대 입주자 모집 공고"),
                         "2026년 마포구 신혼부부,청년(수요자맞춤형)주택 잔여세대")
        # "공고문"·"표준모집공고문"으로 끝나도 "공고"와 똑같이 지웁니다.
        self.assertEqual(cr.clean_title("[토지임대부 사회주택] 옥류서원 입주자 모집 공고문"), "옥류서원")
        self.assertEqual(cr.clean_title("마산삼계2공임50년 예비입주자 모집공고문"),
                         cr.clean_title("마산삼계2공임50년 예비입주자 모집공고"))
        # "예비입주자"는 통째로 남깁니다. "입주자"만 지우면 제목이 "… 예비"로 끝납니다.
        self.assertEqual(cr.clean_title("마산삼계2공임50년 예비입주자 모집공고문"), "마산삼계2공임50년 예비입주자")
        self.assertEqual(cr.clean_title("의정부송산3단지 공임50년 예비입주자 표준모집공고문"),
                         "의정부송산3단지 공임50년 예비입주자")
        self.assertEqual(cr.clean_title("[경기남부] 집주인 임대주택 예비입주자 모집공고"), "집주인 임대주택 예비입주자")
        self.assertEqual(cr.clean_title("[경기북부] 2026년 기숙사형 청년주택 예비입주자 모집공고 (구리시, 남성전용)"),
                         "2026년 기숙사형 청년주택 예비입주자")
        self.assertEqual(cr.clean_title("[정정공고]2026 하남시 장기전세 예비입주자 모집공고"), "2026 하남시 장기전세 예비입주자")
        self.assertEqual(cr.clean_title("행복주택 예비 입주자 모집 공고"), "행복주택 예비 입주자")
        self.assertEqual(cr.clean_title("행복주택 추가 예비입주자 모집 재공고"), "행복주택 추가 예비입주자")
        self.assertEqual(cr.clean_title("예비입주자 모집공고"), "예비입주자")
        # "(예비)입주자"도 통째로 남깁니다. "입주자"만 지우면 제목이 "… (예비)"로 끝납니다.
        self.assertEqual(cr.clean_title("[제주지역본부-제주시] 든든전세주택 (예비)입주자 모집 공고(분양전환형)"),
                         "든든전세주택 (예비)입주자")
        self.assertEqual(cr.clean_title("든든전세주택 (예비)입주자 모집(분양전환형)"), "든든전세주택 (예비)입주자(분양전환형)")
        self.assertEqual(cr.clean_title("든든전세주택 (예비)입주자 추가모집"), "든든전세주택 (예비)입주자")
        self.assertEqual(cr.clean_title("해링턴 플레이스 문래"), "해링턴 플레이스 문래")
        # 블록 번호 괄호는 번호만 남기고(같은 이름의 다른 블록과 구분), 끝의 "공공분양주택"은 지웁니다.
        self.assertEqual(cr.clean_title("부천대장 하우스토리 디센트(부천대장지구 A2BL) 공공분양주택"),
                         "부천대장 하우스토리 디센트 A2BL")
        self.assertEqual(cr.clean_title("왕숙 한신더휴 센텀(남양주 왕숙 A-17BL) 공공분양주택"), "왕숙 한신더휴 센텀 A-17BL")
        self.assertEqual(cr.clean_title("계양신도시 카이브 유보라(AC4BL)"), "계양신도시 카이브 유보라 AC4BL")
        self.assertEqual(cr.clean_title("엘리프 검단 포레듀(AA32블록)(4차)"), "엘리프 검단 포레듀 AA32블록(4차)")
        # 번호 안에 -가 있어도 앞부분을 잘라내지 않습니다.
        self.assertEqual(cr.clean_title("용인반도체클러스터 동일하이빌 파크밸리 2단지(D1-2블록)"),
                         "용인반도체클러스터 동일하이빌 파크밸리 2단지 D1-2블록")
        self.assertEqual(cr.clean_title("검암역 푸르지오 프라베뉴 (B-1BL) 공공분양주택"), "검암역 푸르지오 프라베뉴 B-1BL")
        self.assertEqual(cr.clean_title("가나 더샵(가나지구5블록)"), "가나 더샵 5블록")
        # 번호 없는 괄호나 블록 뒤에 다른 말이 이어지는 괄호는 그대로 둡니다.
        self.assertEqual(cr.clean_title("캐슬앤파밀리에 디아트(4-1생활권 L2블록 수루배마을2단지)"),
                         "캐슬앤파밀리에 디아트(4-1생활권 L2블록 수루배마을2단지)")
        self.assertEqual(cr.clean_title("시흥하중지구 A1블록 신혼희망타운(공공분양) 추가입주자모집공고"),
                         "시흥하중지구 A1블록 신혼희망타운(공공분양)")
        self.assertEqual(cr.clean_title("인천 검단신도시 AB13블록 호반써밋Ⅲ"), "인천 검단신도시 AB13블록 호반써밋Ⅲ")
        self.assertEqual(cr.clean_title("리아츠 더 인천(24차)"), "리아츠 더 인천(24차)")
        self.assertEqual(cr.clean_title("화성동탄 행복주택"), "화성동탄 행복주택")
        # 재공고·정정공고는 "공고"만이 아니라 통째로 지웁니다.
        self.assertEqual(cr.clean_title("양주옥정 A-4 행복주택 입주자 모집 재공고"), "양주옥정 A-4 행복주택")
        self.assertEqual(cr.clean_title("화성동탄 국민임대 입주자모집 정정공고"), "화성동탄 국민임대")
        self.assertEqual(cr.clean_title("평택고덕 A-1블록 재공고문(2차)"), "평택고덕 A-1블록")
        # 끝의 괄호가 공고일을 적은 것이면("공고"나 날짜가 들어 있으면) 괄호와 그 앞의 "모집"을 함께 지웁니다.
        self.assertEqual(cr.clean_title("광주첨단 H-1BL 행복주택 예비입주자 모집(2026.12.15.공고)"),
                         "광주첨단 H-1BL 행복주택 예비입주자")
        self.assertEqual(cr.clean_title("나주용산1 영구임대주택 예비입주자 모집 (입주자모집공고일 : 2026.11.30.)"),
                         "나주용산1 영구임대주택 예비입주자")
        self.assertEqual(cr.clean_title("영광도동 국민임대주택 예비입주자 모집(2026.11.16. 공고)"), "영광도동 국민임대주택 예비입주자")
        self.assertEqual(cr.clean_title("청주시 다자녀 매입임대주택 예비입주자 모집(261029공고)"), "청주시 다자녀 매입임대주택 예비입주자")
        self.assertEqual(cr.clean_title("전주삼천6단지 50년공공임대주택 예비입주자 모집(정정공고)"),
                         "전주삼천6단지 50년공공임대주택 예비입주자")
        self.assertEqual(cr.clean_title("인천논현 LH16단지 (인천논현4 1블록) 창업지원주택 입주자 모집[인정업종 확대]"
                                        "(입주자모집공고일 : 2026.11.19.)"), "인천논현 LH16단지 1블록 창업지원주택")
        # 공고일이 아닌 괄호는 남깁니다. 평형·공급 방식처럼 공고를 구분하는 말입니다. 바로 앞의 "모집"만 지웁니다.
        self.assertEqual(cr.clean_title("구미도량2지구3단지 국민임대주택 예비입주자 모집(36,45형)"),
                         "구미도량2지구3단지 국민임대주택 예비입주자(36,45형)")
        self.assertEqual(cr.clean_title("칠곡왜관4 국민임대아파트 예비입주자 모집 (39형, 46형)"),
                         "칠곡왜관4 국민임대아파트 예비입주자(39형, 46형)")
        self.assertEqual(cr.clean_title("파주운정A20BL(산내2) 10년 공공임대주택리츠 예비입주자모집(무순위)"),
                         "파주운정A20BL(산내2) 10년 공공임대주택리츠 예비입주자(무순위)")
        # "모집" 앞의 입주자·추가도 함께 지웁니다. "입주자격완화"의 "입주자"는 건드리지 않습니다.
        self.assertEqual(cr.clean_title("완주삼례A-1 행복주택 입주자격완화 입주자 모집(동호지정,선계약후검증)"),
                         "완주삼례A-1 행복주택 입주자격완화(동호지정,선계약후검증)")
        self.assertEqual(cr.clean_title("익산제3일반산단 행복주택 입주자격완화 추가모집(동호지정,선계약후검증)"),
                         "익산제3일반산단 행복주택 입주자격완화(동호지정,선계약후검증)")
        self.assertEqual(cr.clean_title("포항블루밸리 행복주택 입주자모집(3개월분 임대료 면제, 선착순 동호지정)", limit=60),
                         "포항블루밸리 행복주택(3개월분 임대료 면제, 선착순 동호지정)")
        # "모집"을 지운 뒤 "공공분양주택"이 괄호 앞에 남으면 그것도 지웁니다.
        self.assertEqual(cr.clean_title("[정정공고]익산평화 공공분양주택 추가 입주자모집(5년 무이자할부)"), "익산평화(5년 무이자할부)")
        # 괄호 앞이 "모집"이 아니면 그대로 둡니다.
        self.assertEqual(cr.clean_title("지웰 엘리움 양주 덕계역(2회차)"), "지웰 엘리움 양주 덕계역(2회차)")
        self.assertEqual(cr.clean_title("고창 데시앙 2블록(공공분양)"), "고창 데시앙 2블록(공공분양)")
        # "모집" 앞의 입주자·추가·최초·정례는 순서와 상관없이 함께 지웁니다.
        self.assertEqual(cr.clean_title("양산사송 A-8BL 행복주택 입주자격완화 입주자 추가모집"), "양산사송 A-8BL 행복주택 입주자격완화")
        self.assertEqual(cr.clean_title("정선사북 행복주택 입주자 추가모집"), cr.clean_title("정선사북 행복주택 추가 입주자모집"))
        self.assertEqual(cr.clean_title("고흥도양 통합공공임대(고령자복지주택) 최초 입주자모집(2026.12.03.공고)"),
                         "고흥도양 통합공공임대(고령자복지주택)")
        self.assertEqual(cr.clean_title("부산모라 1블록 통합공공임대 입주자 최초모집('26.10.15 공고)"), "부산모라 1블록 통합공공임대")
        self.assertEqual(cr.clean_title("부산광역시 국민임대주택 예비입주자 정례모집 공고(2026.11.16.)"),
                         "부산광역시 국민임대주택 예비입주자")
        self.assertEqual(cr.clean_title("담양삼만 통합공공임대(일자리연계형 지원주택) 입주자 추가 모집(2026.10.29. 공고)"),
                         "담양삼만 통합공공임대(일자리연계형 지원주택)")
        self.assertEqual(cr.clean_title("행복주택 예비입주자 추가모집"), "행복주택 예비입주자")
        # 끝의 "공공분양주택" 뒤에 괄호가 있으면 괄호는 남기고 "공공분양주택"만 지웁니다.
        self.assertEqual(cr.clean_title("시흥거모지구 A-10블록 공공분양주택(본청약)"), "시흥거모지구 A-10블록(본청약)")
        self.assertEqual(cr.clean_title("고덕신도시 아테라 A-63블록 공공분양주택(3차)"), "고덕신도시 아테라 A-63블록(3차)")
        self.assertEqual(cr.clean_title("원주무실 A-2블록 공공분양 잔여세대 추가 입주자모집 공고(순번추첨 동호지정 및 선착순)"),
                         "원주무실 A-2블록 공공분양 잔여세대")
        # 맨 앞에 붙은 8자리 날짜는 지웁니다. 대괄호 뒤에 와도 같습니다.
        self.assertEqual(cr.clean_title("20261207_부천시 행복주택 예비입주자 모집공고"), "부천시 행복주택 예비입주자")
        self.assertEqual(cr.clean_title("[정정공고]20261207_부천시 행복주택 예비입주자 모집공고"), "부천시 행복주택 예비입주자")
        self.assertEqual(cr.clean_title("20261207-부천시 행복주택"), "부천시 행복주택")
        self.assertEqual(cr.clean_title("20261207 부천시 행복주택"), "부천시 행복주택")
        # 연도만 있거나, 날짜가 아닌 숫자거나, 맨 앞이 아니면 그대로 둡니다.
        self.assertEqual(cr.clean_title("2026 하남시 장기전세 예비입주자 모집공고"), "2026 하남시 장기전세 예비입주자")
        self.assertEqual(cr.clean_title("2026년 3차 청년 매입임대주택"), "2026년 3차 청년 매입임대주택")
        self.assertEqual(cr.clean_title("20261307_부천시 행복주택"), "20261307_부천시 행복주택")
        self.assertEqual(cr.clean_title("202612071_부천시 행복주택"), "202612071_부천시 행복주택")
        self.assertEqual(cr.clean_title("20261207부천시 행복주택"), "20261207부천시 행복주택")
        self.assertEqual(cr.clean_title("부천시 20261207_행복주택"), "부천시 20261207_행복주택")
        # 날짜를 지우면 남는 것이 없을 때는 원래 이름을 씁니다.
        self.assertEqual(cr.clean_title("20261207_"), "20261207_")
        self.assertEqual(cr.clean_title("[공고]"), "[공고]")
        long_name = "가" * 50
        self.assertEqual(cr.clean_title(long_name), "가" * (cr.TITLE_MAX - 1) + "…")

    def test_format_line_escapes_html(self):
        row = {
            "_type": "APT", "SUBSCRPT_AREA_CODE_NM": "서울", "HOUSE_NM": "래미안 <원베일리>",
            "HOUSE_SECD_NM": "APT", "HOUSE_DTL_SECD_NM": "민영", "TOT_SUPLY_HSHLDCO": "1024",
            "_phases": [("특공", "2026-11-10", "2026-11-10"), ("1순위", "2026-11-11", "2026-11-12")],
            "PBLANC_URL": "https://www.applyhome.co.kr/notice?a=1&b=2",
            "_special": {"신생아": 52, "신혼": 0},
        }
        self.assertEqual(cr.format_line(row), (
            '▪️ <b><a href="https://www.applyhome.co.kr/notice?a=1&amp;b=2">래미안 &lt;원베일리&gt;</a></b>\n'
            "   서울 · 민영 1,024세대\n"
            "   📅 특공 11/10 → 1순위 11/11~11/12\n"
            "   👶 신생아 52"))

    def test_format_line_escapes_every_text_from_the_apis(self):
        row = {
            "_type": "LH", "SUBSCRPT_AREA_CODE_NM": "경기<남부>", "HOUSE_NM": "A&B 행복주택",
            "HOUSE_DTL_SECD_NM": "LH 행복주택<청년>",
            "_phases": [("고령자<만65세 이상>", "2026-11-20", "2026-11-21")],
        }
        self.assertEqual(cr.format_line(row), (
            "▪️ <b>A&amp;B 행복주택</b>\n"
            "   경기&lt;남부&gt; · LH 행복주택&lt;청년&gt;\n"
            "   📅 고령자&lt;만65세 이상&gt; 11/20(금)~11/21(토)"))

    def test_format_line_shows_the_city_for_province_notices(self):
        row = {"_type": "APT", "SUBSCRPT_AREA_CODE_NM": "경기", "HOUSE_NM": "X", "HOUSE_DTL_SECD_NM": "민영",
               "HSSPLY_ADRES": "경기도 의정부시 의정부동 224-5번지 일원", "_phases": []}
        self.assertEqual(cr.format_line(row), "▪️ <b>X</b>\n   경기 의정부시 · 민영")

    def test_format_line_shows_the_winner_announcement_date_after_the_phases(self):
        row = {"_type": "APT", "SUBSCRPT_AREA_CODE_NM": "서울", "HOUSE_NM": "X", "HOUSE_DTL_SECD_NM": "민영",
               "_phases": [("특공", "2026-11-23", "2026-11-23")], "PBLANC_URL": "https://a.example/x"}
        name = '▪️ <b><a href="https://a.example/x">X</a></b>\n   서울 · 민영\n'
        # 일정이 여러 단계면 요일을 빼고 화살표로 잇고, 한 단계뿐이면 요일을 씁니다.
        self.assertEqual(cr.format_line(dict(row, PRZWNER_PRESNATN_DE="2026-12-02")),
                         name + "   📅 특공 11/23 → 발표 12/2")
        for missing in ("", "미정", "추후 공지"):
            self.assertEqual(cr.format_line(dict(row, PRZWNER_PRESNATN_DE=missing)), name + "   📅 특공 11/23(월)")

    SECOND_RANK_ROW = {
        "_type": "APT", "SUBSCRPT_AREA_CODE_NM": "서울", "HOUSE_NM": "X", "HOUSE_DTL_SECD_NM": "민영",
        "SPSPLY_RCEPT_BGNDE": "2026-11-23", "SPSPLY_RCEPT_ENDDE": "2026-11-23",
        "GNRL_RNK1_CRSPAREA_RCPTDE": "2026-11-24", "GNRL_RNK1_CRSPAREA_ENDDE": "2026-11-24",
        "GNRL_RNK2_CRSPAREA_RCPTDE": "2026-11-25", "GNRL_RNK2_CRSPAREA_ENDDE": "2026-11-25",
        "PRZWNER_PRESNATN_DE": "2026-12-02",
    }

    def with_second_rank(self, **changes):
        row = dict(self.SECOND_RANK_ROW, **changes)
        cr.attach_second_rank([row])
        return row

    def test_format_line_shows_an_attached_second_rank_date_between_the_phases_and_the_announcement(self):
        head = "▪️ <b>X</b>\n   서울 · 민영\n"
        self.assertEqual(cr.format_line(self.with_second_rank()),
                         head + "   📅 특공 11/23 → 1순위 11/24 → 2순위 11/25 → 발표 12/2")
        # 지역별로 나뉜 2순위는 1순위처럼 가장 이른 시작~가장 늦은 종료로 묶습니다.
        split = self.with_second_rank(GNRL_RNK2_ETC_GG_RCPTDE="2026-11-26", GNRL_RNK2_ETC_GG_ENDDE="2026-11-26",
                                      GNRL_RNK2_ETC_AREA_RCPTDE="2026-11-26")
        self.assertEqual(cr.format_line(split),
                         head + "   📅 특공 11/23 → 1순위 11/24 → 2순위 11/25~11/26 → 발표 12/2")
        # 붙이지 않은 공고와 2순위 날짜가 없는 공고는 지금처럼 나옵니다.
        plain = head + "   📅 특공 11/23 → 1순위 11/24 → 발표 12/2"
        self.assertEqual(cr.format_line(self.SECOND_RANK_ROW), plain)
        self.assertEqual(cr.format_line(self.with_second_rank(GNRL_RNK2_CRSPAREA_RCPTDE=None)), plain)

    def test_second_rank_date_is_never_bold_or_marked(self):
        def always(begin, end):
            return True

        def mark(begin, end):
            return " D-1"

        self.assertEqual(cr.format_line(self.with_second_rank(), always, mark).splitlines()[-1],
                         "   📅 <b>특공 11/23 D-1</b> → <b>1순위 11/24 D-1</b> → 2순위 11/25 → <b>발표 12/2 D-1</b>")

    def test_second_rank_date_is_not_mixed_into_a_schedule_from_lh(self):
        merged = self.with_second_rank(_phases=[("특공", "2026-11-23", "2026-11-23"),
                                                ("일반", "2026-11-24", "2026-11-25")])
        self.assertNotIn("_second", merged)
        self.assertEqual(cr.format_line(merged).splitlines()[-1], "   📅 특공 11/23 → 일반 11/24~11/25 → 발표 12/2")

    def test_second_rank_date_does_not_count_as_a_phase(self):
        row = self.with_second_rank()
        self.assertEqual(row["_second"], ("2순위", "2026-11-25", "2026-11-25"))
        self.assertEqual([label for label, _, _ in cr.phases(row)], ["특공", "1순위"])
        self.assertEqual(cr.last_date(row), "2026-11-24")

    def test_format_line_marks_price_capped_notices(self):
        row = {"_type": "APT", "SUBSCRPT_AREA_CODE_NM": "서울", "HOUSE_NM": "X", "HOUSE_DTL_SECD_NM": "국민",
               "_phases": []}
        self.assertEqual(cr.format_line(dict(row, PARCPRC_ULS_AT="Y", TOT_SUPLY_HSHLDCO=548)),
                         "▪️ <b>X</b>\n   서울 · 국민 548세대 · 분상제")
        self.assertEqual(cr.format_line(dict(row, PARCPRC_ULS_AT="Y")), "▪️ <b>X</b>\n   서울 · 국민 · 분상제")
        self.assertEqual(cr.format_line(dict(row, PARCPRC_ULS_AT="N", TOT_SUPLY_HSHLDCO=548)),
                         "▪️ <b>X</b>\n   서울 · 국민 548세대")

    def test_format_price(self):
        self.assertEqual(cr.format_price(182700), "18.3억")
        self.assertEqual(cr.format_price(177500), "17.8억")
        self.assertEqual(cr.format_price(110100), "11억")
        self.assertEqual(cr.format_price(99960), "10억")
        self.assertEqual(cr.format_price(10000), "1억")
        self.assertEqual(cr.format_price(9500), "9,500만")

    def test_format_prices_lists_each_area_or_just_both_ends_when_there_are_many(self):
        self.assertEqual(cr.format_prices([(84, 182700, 34)]), "34평 18.3억")
        self.assertEqual(cr.format_prices([(59, 63720, 25), (74, 75423, 31), (84, 86314, 35), (99, 127200, None)]),
                         "25평 6.4억 · 31평 7.5억 · 35평 8.6억 · 99㎡ 12.7억")
        self.assertEqual(cr.format_prices([(45, 65800, 19), (59, 95600, 24), (70, 110100, 29), (84, 139100, 34),
                                           (126, 202100, 49)]),
                         "19평 6.6억 ~ 49평 20.2억 (평형 5개)")

    def test_supply_area_becomes_rounded_pyeong(self):
        self.assertEqual(cr.to_pyeong(115.3774), 35)
        self.assertEqual(cr.to_pyeong(111.357), 34)
        self.assertEqual(cr.to_pyeong(81.0969), 25)
        self.assertIsNone(cr.to_pyeong(0.0))
        self.assertEqual((cr.to_float("1,234.5"), cr.to_float(None), cr.to_float("-")), (1234.5, 0.0, 0.0))

    def test_format_line_puts_prices_between_the_schedule_and_the_family_quota(self):
        row = {"_type": "APT", "SUBSCRPT_AREA_CODE_NM": "서울", "HOUSE_NM": "X", "HOUSE_DTL_SECD_NM": "민영",
               "_phases": [("특공", "2026-11-23", "2026-11-23")], "_prices": [(59, 98000, 25), (84, 132000, 34)],
               "_special": {"신생아": 3}}
        head = "▪️ <b>X</b>\n   서울 · 민영\n   📅 특공 11/23(월)\n"
        self.assertEqual(cr.format_line(row), head + "   💰 25평 9.8억 · 34평 13.2억\n   👶 신생아 3")
        self.assertEqual(cr.format_line(dict(row, _prices=[])), head + "   👶 신생아 3")

    def test_format_repeat_keeps_only_the_relevant_phases(self):
        row = {"_type": "APT", "SUBSCRPT_AREA_CODE_NM": "경기", "HOUSE_NM": "A&B 자이",
               "HSSPLY_ADRES": "경기도 의정부시 의정부동", "TOT_SUPLY_HSHLDCO": 414, "_special": {"신혼": 3},
               "_phases": [("특공<청년>", "2026-11-16", "2026-11-16"), ("1순위", "2026-11-17", "2026-11-18")],
               "PBLANC_URL": "https://a.example/x?a=1&b=2"}

        def on_monday(begin, end):
            return begin == "2026-11-16"

        self.assertEqual(cr.format_repeat(row, on_monday),
                         '▪️ <b><a href="https://a.example/x?a=1&amp;b=2">A&amp;B 자이</a></b> — 특공&lt;청년&gt; 11/16(월)')
        self.assertEqual(cr.format_repeat(dict(row, PBLANC_URL=""), on_monday),
                         "▪️ <b>A&amp;B 자이</b> — 특공&lt;청년&gt; 11/16(월)")

    def test_notice_name_marks_a_correction_after_the_name(self):
        row = {"_type": "LH", "HOUSE_NM": "[정정공고]20261207_부천시 행복주택 예비입주자 모집공고",
               "PBLANC_URL": "https://apply.lh.or.kr/notice"}
        self.assertEqual(cr.notice_name(row),
                         '<b><a href="https://apply.lh.or.kr/notice">부천시 행복주택 예비입주자 (정정)</a></b>')
        self.assertEqual(cr.notice_name(dict(row, PBLANC_URL="")), "<b>부천시 행복주택 예비입주자 (정정)</b>")
        # 띄어 쓴 표기와 다른 출처의 공고도 같습니다.
        self.assertEqual(cr.notice_name({"_type": "SH", "HOUSE_NM": "[ 정정 공고 ] 고덕강일 입주자 모집 공고"}),
                         "<b>고덕강일 (정정)</b>")
        # 정정공고가 아니면 붙이지 않습니다. 다른 대괄호나 "정정"이 든 이름도 마찬가지입니다.
        self.assertEqual(cr.notice_name({"_type": "LH", "HOUSE_NM": "[경기북부] 청년 매입임대주택 예비입주자 모집공고"}),
                         "<b>청년 매입임대주택 예비입주자</b>")
        self.assertEqual(cr.notice_name({"_type": "LH", "HOUSE_NM": "화성동탄 국민임대 입주자모집 정정공고"}),
                         "<b>화성동탄 국민임대</b>")

    def test_notice_name_keeps_a_marked_title_within_the_limit(self):
        row = {"_type": "LH", "HOUSE_NM": "[정정공고]" + "가" * 50}
        text = cr.notice_name(row)[len("<b>"):-len("</b>")]
        self.assertEqual(text, "가" * (cr.TITLE_MAX - len(" (정정)") - 1) + "… (정정)")
        self.assertEqual(len(text), cr.TITLE_MAX)
        # 표시를 붙여 딱 TITLE_MAX자가 되는 이름은 자르지 않습니다.
        fits = "가" * (cr.TITLE_MAX - len(" (정정)"))
        self.assertEqual(cr.notice_name({"_type": "LH", "HOUSE_NM": "[정정공고]" + fits}), "<b>" + fits + " (정정)</b>")

    def test_format_line_and_repeat_show_the_correction_mark(self):
        row = {"_type": "LH", "SUBSCRPT_AREA_CODE_NM": "경기", "HOUSE_NM": "[정정공고]화성동탄 행복주택",
               "HOUSE_DTL_SECD_NM": "LH 행복주택", "_phases": [("접수", "2026-11-16", "2026-11-18")]}
        self.assertEqual(cr.format_line(row).splitlines()[0], "▪️ <b>화성동탄 행복주택 (정정)</b>")
        self.assertEqual(cr.format_repeat(row, lambda begin, end: True),
                         "▪️ <b>화성동탄 행복주택 (정정)</b> — 접수 11/16(월)~11/18(수)")

    def test_format_line_with_missing_fields(self):
        self.assertEqual(cr.format_line({"_type": "SH", "_phases": []}), "▪️ <b>이름미상</b>\n   지역미상 · SH")

    def test_format_line_household_count(self):
        row = {"_type": "SH", "SUBSCRPT_AREA_CODE_NM": "서울", "HOUSE_NM": "X", "_phases": []}
        self.assertEqual(cr.format_line(dict(row, TOT_SUPLY_HSHLDCO=12032)), "▪️ <b>X</b>\n   서울 · SH 12,032세대")
        self.assertEqual(cr.format_line(dict(row, TOT_SUPLY_HSHLDCO=84)), "▪️ <b>X</b>\n   서울 · SH 84세대")
        self.assertEqual(cr.format_line(dict(row, TOT_SUPLY_HSHLDCO=0)), "▪️ <b>X</b>\n   서울 · SH")


class ExcludeTypesTest(unittest.TestCase):
    ROWS = {
        "민영": {"_type": "APT", "HOUSE_SECD_NM": "APT", "HOUSE_DTL_SECD_NM": "민영"},
        "신혼희망타운 국민": {"_type": "APT", "HOUSE_SECD_NM": "신혼희망타운", "HOUSE_DTL_SECD_NM": "국민"},
        "무순위·잔여": {"_type": "무순위·잔여"},
        "임의공급": {"_type": "임의공급"},
        "공공지원민간임대": {"_type": "공공지원 민간임대", "HOUSE_DETAIL_SECD_NM": "공공지원민간임대"},
        "LH 행복주택": {"_type": "LH", "HOUSE_DTL_SECD_NM": "LH 행복주택"},
        "SH 분양": {"_type": "SH", "HOUSE_DTL_SECD_NM": "SH 분양"},
    }

    def excluded(self, setting):
        words = cr.parse_exclude_types(setting)
        return [label for label, row in self.ROWS.items() if cr.excluded_type(row, words)]

    def test_rows_are_the_types_the_report_shows(self):
        self.assertEqual([cr.house_type(row) for row in self.ROWS.values()], list(self.ROWS))

    def test_word_found_in_the_shown_type_excludes_the_notice(self):
        self.assertEqual(self.excluded("무순위,임의공급"), ["무순위·잔여", "임의공급"])
        self.assertEqual(self.excluded("LH"), ["LH 행복주택"])
        self.assertEqual(self.excluded("임대"), ["공공지원민간임대"])
        self.assertEqual(self.excluded("국민"), ["신혼희망타운 국민"])

    def test_spaces_and_letter_case_do_not_matter(self):
        self.assertEqual(self.excluded(" 공공지원 민간임대 , lh행복 ,sh 분양"),
                         ["공공지원민간임대", "LH 행복주택", "SH 분양"])

    def test_empty_setting_excludes_nothing(self):
        for setting in ("", " ", ",", " , "):
            with self.subTest(setting=setting):
                self.assertEqual(cr.parse_exclude_types(setting), [])
                self.assertEqual(self.excluded(setting), [])


class BuildReportTest(unittest.TestCase):
    @staticmethod
    def row(row_id, area, phases, **extra):
        row = {"_type": "APT", "_id": row_id, "SUBSCRPT_AREA_CODE_NM": area,
               "HOUSE_NM": row_id, "RCRIT_PBLANC_DE": "2026-11-01", "_phases": phases}
        row.update(extra)
        return row

    @staticmethod
    def sections(report):
        """구분선으로 나눈 섹션들입니다. 머리글(제목·요약)은 뺍니다."""
        return report.split("\n\n" + cr.SECTION_RULE + "\n")[1:]

    def test_sections(self):
        new = self.row("new", "서울", [("특공", "2026-11-20", "2026-11-20")],
                       RCRIT_PBLANC_DE="2026-11-13", _special={"신혼": 10})
        opening = self.row("opening", "경기", [("1순위", "2026-11-13", "2026-11-14")])
        closing = self.row("closing", "인천", [("접수", "2026-11-10", "2026-11-13")])
        tomorrow = self.row("tomorrow", "인천", [("접수", "2026-11-10", "2026-11-14")])
        later = self.row("later", "서울", [("접수", "2026-11-14", "2026-11-16")])
        seen = {row["_id"]: "2026-11-01" for row in (opening, closing, tomorrow, later)}

        report, counts = cr.build_report([new, opening, closing, tomorrow, later], TODAY, seen=seen)

        self.assertEqual(counts, [("새 공고", 1), ("특공 예정", 1), ("오늘 접수", 2), ("내일 마감", 2)])
        # 알림 미리보기에 보이는 첫 두 줄에 섹션별 건수가 나옵니다.
        self.assertTrue(report.startswith("🏠 <b>청약 데일리 리포트</b> · 11/13(금)\n"
                                          "🆕 새 공고 1 · 👶 특공 1 · 📬 오늘 2 · ⏰ 마감 2\n\n" + cr.SECTION_RULE + "\n"))
        sections = [section.split("\n\n") for section in self.sections(report)]
        self.assertEqual([section[0] for section in sections], [
            "<b>🆕 새로 올라온 공고 (지난 리포트 이후)</b>",
            "<b>👶 신생아·신혼 특공 접수 예정 (14일 내)</b>",
            "<b>📬 오늘 접수 (시작·마감)</b>",
            "<b>⏰ 내일 마감</b>",
        ])
        self.assertEqual(sections[0][1:], ["▪️ <b>new</b>\n   서울 · APT\n   📅 특공 11/20(금)\n   👶 신혼 10"])
        self.assertEqual(sections[1][1:], ["▪️ <b>new</b> — 특공 11/20(금) D-7"])
        # 오늘 시작하는 접수와 오늘 끝나는 접수가 한 섹션에 나오고, 내일 끝나는 접수는 따로 나옵니다.
        self.assertEqual(sections[2][1:], [
            "▪️ <b>opening</b>\n   경기 · APT\n   📅 <b>1순위 11/13(금)~11/14(토)</b>",
            "▪️ <b>closing</b>\n   인천 · APT\n   📅 <b>접수 11/10(화)~11/13(금)</b>"])
        self.assertEqual(sections[3][1:], [
            "▪️ <b>opening</b> — 1순위 11/13(금)~11/14(토)",
            "▪️ <b>tomorrow</b>\n   인천 · APT\n   📅 <b>접수 11/10(화)~11/14(토)</b>"])
        self.assertNotIn("later", report)

    def test_only_the_phase_that_puts_a_notice_in_a_day_section_is_bold(self):
        today = self.row("a", "서울", [("특공", "2026-11-13", "2026-11-13"), ("1순위", "2026-11-14", "2026-11-14"),
                                      ("일반", "2026-11-16", "2026-11-17")])
        tomorrow = self.row("b", "서울", [("특공", "2026-11-14", "2026-11-14"), ("1순위", "2026-11-16", "2026-11-16")])
        report, _ = cr.build_report([today, tomorrow], TODAY, seen={"a": "2026-11-01", "b": "2026-11-01"})
        self.assertEqual(self.sections(report), [
            "<b>📬 오늘 접수 (시작·마감)</b>\n\n▪️ <b>a</b>\n   서울 · APT\n"
            "   📅 <b>특공 11/13</b> → 1순위 11/14 → 일반 11/16~11/17",
            "<b>⏰ 내일 마감</b>\n\n▪️ <b>a</b> — 1순위 11/14(토)\n\n"
            "▪️ <b>b</b>\n   서울 · APT\n   📅 <b>특공 11/14</b> → 1순위 11/16",
        ])

    def test_upcoming_section_is_titled_with_the_special_supply_kinds_asked_for(self):
        row = self.row("a", "서울", [("특공", "2026-11-16", "2026-11-16")], _special={"생애최초": 7})
        seen = {row["_id"]: "2026-11-01"}
        report, counts = cr.build_report([row], TODAY, seen=seen, kinds=("신생아", "신혼", "생애최초"))
        self.assertEqual(self.sections(report)[0].splitlines()[0],
                         "<b>👶 신생아·신혼·생애최초 특공 접수 예정 (14일 내)</b>")
        self.assertEqual(counts, [("특공 예정", 1)])
        self.assertIn("   👶 생애최초 7", report)
        self.assertIn("<b>👶 신생아·신혼 특공 접수 예정 (14일 내)</b>", cr.build_report([row], TODAY, seen=seen)[0])

    def test_a_notice_is_written_in_full_only_in_the_first_section_it_appears_in(self):
        row = self.row("a", "서울", [("특공", "2026-11-13", "2026-11-13"), ("1순위", "2026-11-14", "2026-11-14"),
                                    ("일반", "2026-11-16", "2026-11-17")],
                       RCRIT_PBLANC_DE="2026-11-13", _special={"신혼": 10}, PBLANC_URL="https://a.example/x")
        report, counts = cr.build_report([row], TODAY, seen={})
        name = '▪️ <b><a href="https://a.example/x">a</a></b>'
        self.assertEqual(self.sections(report), [
            "<b>🆕 새로 올라온 공고 (지난 리포트 이후)</b>\n\n" + name + "\n   서울 · APT\n"
            "   📅 특공 11/13 → 1순위 11/14 → 일반 11/16~11/17\n   👶 신혼 10",
            "<b>👶 신생아·신혼 특공 접수 예정 (14일 내)</b>\n\n"
            + name + " — 특공 11/13(금) D-day · 1순위 11/14(토) · 일반 11/16(월)~11/17(화)",
            "<b>📬 오늘 접수 (시작·마감)</b>\n\n" + name + " — 특공 11/13(금)",
            "<b>⏰ 내일 마감</b>\n\n" + name + " — 1순위 11/14(토)",
        ])
        # 한 줄로 줄여도 섹션별 건수에는 그대로 셉니다.
        self.assertEqual(counts, [("새 공고", 1), ("특공 예정", 1), ("오늘 접수", 1), ("내일 마감", 1)])

    def test_family_section_lists_the_soonest_application_first_with_days_left(self):
        def family(row_id, area, begin):
            return self.row(row_id, area, [("특공", begin, begin), ("1순위", "2026-11-26", "2026-11-26")],
                            _special={"신혼": 1})
        rows = [family("경기 늦음", "경기", "2026-11-25"), family("서울 이름", "서울", "2026-11-16"),
                family("인천 오늘", "인천", "2026-11-13")]
        report, _ = cr.build_report(rows, TODAY, seen={r["_id"]: "2026-11-01" for r in rows})
        self.assertEqual([block.split("\n")[:3] for block in self.sections(report)[0].split("\n\n")[1:]], [
            ["▪️ <b>인천 오늘</b>", "   인천 · APT", "   📅 특공 11/13 D-day → 1순위 11/26"],
            ["▪️ <b>서울 이름</b>", "   서울 · APT", "   📅 특공 11/16 D-3 → 1순위 11/26"],
            ["▪️ <b>경기 늦음</b>", "   경기 · APT", "   📅 특공 11/25 D-12 → 1순위 11/26"],
        ])

    def test_family_section_leaves_out_a_notice_whose_special_supply_is_over(self):
        seen = {"지남": "2026-11-01", "남음": "2026-11-01"}
        over = self.row("지남", "경기", [("특공", "2026-11-12", "2026-11-12"), ("1순위", "2026-11-13", "2026-11-13")],
                        _special={"신혼": 3})
        left = self.row("남음", "경기", [("특공", "2026-11-16", "2026-11-16"), ("1순위", "2026-11-17", "2026-11-17")],
                        _special={"신혼": 3})
        report, counts = cr.build_report([over, left], TODAY, seen=seen)
        upcoming, due = self.sections(report)[:2]
        self.assertEqual(counts, [("특공 예정", 1), ("오늘 접수", 1)])
        self.assertIn("<b>남음</b>", upcoming)
        self.assertNotIn("지남", upcoming)
        # 특공이 끝난 단지는 1순위 접수일에 오늘 접수 섹션에서 자세히 나옵니다.
        self.assertEqual(due.split("\n\n")[1], "▪️ <b>지남</b>\n   경기 · APT\n"
                                              "   📅 특공 11/12 → <b>1순위 11/13</b>\n   👶 신혼 3")
        # 특공이 끝난 단지만 있으면 섹션이 생기지 않습니다.
        self.assertEqual(cr.build_report([over], TODAY, seen=seen)[1], [("오늘 접수", 1)])

    def test_family_section_counts_any_phase_when_a_notice_has_no_special_supply_phase(self):
        # LH 임대처럼 특공 단계가 따로 없는 공고는 전과 같이 어느 단계든 곧 시작하면 올립니다.
        single = self.row("임대", "서울", [("접수", "2026-11-20", "2026-11-24")], _special={"신혼": None})
        early = self.row("당첨자 먼저", "서울", [("사전청약당첨자", "2026-11-10", "2026-11-11"),
                                             ("특공", "2026-11-30", "2026-11-30"), ("일반", "2026-12-01", "2026-12-01")],
                         _special={"신생아": 2})
        late = self.row("특공 멀음", "서울", [("사전청약당첨자", "2026-11-16", "2026-11-16"),
                                           ("특공", "2026-11-30", "2026-11-30")], _special={"신생아": 2})
        rows = [single, early, late]
        _, counts = cr.build_report(rows, TODAY, seen={r["_id"]: "2026-11-01" for r in rows})
        self.assertEqual(counts, [("특공 예정", 1)])
        report, _ = cr.build_report([single], TODAY, seen={"임대": "2026-11-01"})
        self.assertIn("<b>임대</b>", self.sections(report)[0])

    def test_days_left(self):
        self.assertEqual(cr.days_left("2026-11-13", TODAY), "D-day")
        self.assertEqual(cr.days_left("2026-11-16", TODAY), "D-3")

    def test_open_apt_notices_with_the_same_announcement_date_are_flagged_at_the_end(self):
        def apt(row_id, area, begin, announced, **extra):
            return self.row(row_id, area, [("특공", begin, begin)], PRZWNER_PRESNATN_DE=announced,
                            _special={"신혼": 1}, **extra)
        rows = [
            apt("B&C 자이", "서울", "2026-11-23", "2026-12-01"),
            apt("A 래미안", "경기", "2026-11-24", "2026-12-01"),
            apt("D 힐스", "서울", "2026-11-25", "2026-12-02"),
            apt("E 지난 단지", "서울", "2026-11-10", "2026-12-02"),  # 접수가 끝난 단지는 뺍니다.
            apt("F 줍줍", "서울", "2026-11-23", "2026-12-02", _type="무순위·잔여"),  # APT만 봅니다.
        ]
        report, counts = cr.build_report(rows, TODAY, seen={r["_id"]: "2026-11-01" for r in rows})
        self.assertTrue(self.sections(report)[-1] == (
            "<b>⚠️ 당첨자 발표일 같음</b>\n한 사람이 둘 다 청약하면 모두 무효입니다.\n\n"
            "▪️ 12/1(화): A 래미안 · B&amp;C 자이"), report)
        self.assertEqual([label for label, _ in counts], ["특공 예정"])

        report, _ = cr.build_report(rows[:1] + rows[2:], TODAY, seen={r["_id"]: "2026-11-01" for r in rows})
        self.assertNotIn("발표일 같음", report)
        # 리포트 본문에 나오지 않는 공고(특공 물량 없음, 새 공고 아님)는 경고에도 넣지 않습니다.
        hidden = dict(rows[1], _special={})
        report, _ = cr.build_report([rows[0], hidden], TODAY, seen={r["_id"]: "2026-11-01" for r in rows})
        self.assertNotIn("발표일 같음", report)

    def test_a_notice_whose_application_is_over_is_not_listed_as_new(self):
        # LH는 당첨자 발표일 수정 같은 정정공고를 마감 뒤에도 새 공고번호로 올립니다.
        over = self.row("[정정공고]지난 임대", "경기", [("마감", "", "2026-09-30")], RCRIT_PBLANC_DE="2026-11-12")
        last_day = self.row("오늘 마감", "경기", [("마감", "", "2026-11-13")], RCRIT_PBLANC_DE="2026-11-12")
        unknown = self.row("일정 모름", "서울", [], RCRIT_PBLANC_DE="2026-11-12")
        for seen in ({}, None):
            with self.subTest(seen=seen):
                report, counts = cr.build_report([over, last_day, unknown], TODAY, seen=seen)
                self.assertEqual(counts, [("새 공고", 2), ("오늘 접수", 1)])
                self.assertNotIn("지난 임대", report)
                self.assertIn("<b>오늘 마감</b>", self.sections(report)[0])
                self.assertIn("<b>일정 모름</b>", self.sections(report)[0])
                # 끝난 공고뿐이면 소식이 없는 날입니다.
                self.assertEqual(cr.build_report([over], TODAY, seen=seen)[1], [])

    def test_first_run_title(self):
        new = self.row("new", "서울", [], RCRIT_PBLANC_DE="2026-11-12")
        report, _ = cr.build_report([new], TODAY)
        self.assertIn("<b>🆕 새로 올라온 공고 (어제~오늘)</b>", report)

    def test_empty_report_with_warning(self):
        report, counts = cr.build_report([], TODAY, ["LH 조회 실패: <timeout>"])
        self.assertEqual(counts, [])
        self.assertEqual(report, "🏠 <b>청약 데일리 리포트</b> · 11/13(금)\n\n"
                                 "오늘은 새로운 공고·접수 소식이 없습니다.\n\n"
                                 "⚠️ LH 조회 실패: &lt;timeout&gt;")


class SecondRankSectionTest(unittest.TestCase):
    def test_second_rank_day_does_not_put_a_notice_in_any_section(self):
        row = dict(FormatTest.SECOND_RANK_ROW, _id="APT:1:1", RCRIT_PBLANC_DE="2026-11-01")
        cr.attach_second_rank([row])
        for today in (date(2026, 11, 24), date(2026, 11, 25)):
            with self.subTest(today=today):
                text, counts = cr.build_report([dict(row)], today, seen={"APT:1:1": "2026-11-01"})
                labels = [label for label, _ in counts]
                # 11/24는 1순위 접수일이라 오늘 접수에만 나오고, 2순위(11/25) 때문에 내일 마감에 나오지는 않습니다.
                self.assertEqual(labels, ["오늘 접수"] if today.day == 24 else [])
                self.assertEqual("2순위 11/25" in text, today.day == 24)
                self.assertNotIn("<b>2순위", text)


class LogWarningsTest(unittest.TestCase):
    @staticmethod
    def logged(warnings, env):
        out = io.StringIO()
        with mock.patch.dict(os.environ, env, clear=True), contextlib.redirect_stdout(out):
            cr.log_warnings(warnings)
        return out.getvalue()

    def test_plain_lines_outside_github_actions(self):
        self.assertEqual(self.logged(["LH 조회 실패: timed out", "SH 조회 실패: x"], {}),
                         "⚠️ LH 조회 실패: timed out\n⚠️ SH 조회 실패: x\n")
        self.assertEqual(self.logged([], {}), "")

    def test_annotations_in_github_actions_stay_on_one_line(self):
        self.assertEqual(
            self.logged(["LH 조회 실패: 100% 응답 없음\n::error::가짜 명령"], {"GITHUB_ACTIONS": "true"}),
            "::warning title=청약 리포트::LH 조회 실패: 100%25 응답 없음%0A::error::가짜 명령\n")


class SplitMessageTest(unittest.TestCase):
    def test_short_text_is_one_chunk(self):
        self.assertEqual(cr.split_message("hello", limit=10), ["hello"])

    def test_long_text_splits_on_lines(self):
        text = "\n".join("line-{:04d}".format(i) for i in range(20))
        chunks = cr.split_message(text, limit=40)
        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(len(c) <= 40 for c in chunks))
        self.assertEqual("\n".join(chunks), text)

    def test_a_notice_stays_in_one_message_and_a_title_is_not_left_alone(self):
        notices = ["▪️ <b>단지{}</b>\n   서울 · APT\n   📅 특공 11/16 → 1순위 11/17\n   👶 신생아 3".format(n)
                   for n in range(6)]
        rule = "\n\n" + cr.SECTION_RULE + "\n"
        text = ("🏠 <b>리포트</b>\n🆕 새 공고 3 · ⏰ 마감 3" + rule
                + "<b>🆕 새 공고</b>\n\n" + "\n\n".join(notices[:3]) + rule
                + "<b>⏰ 내일 마감</b>\n\n" + "\n\n".join(notices[3:]))
        lines = [line for line in text.split("\n") if line]
        for limit in range(92, 260, 7):  # 구분선·제목과 첫 공고를 합친 덩어리(92자)보다는 커야 한 덩어리로 둘 수 있습니다.
            chunks = cr.split_message(text, limit=limit)
            with self.subTest(limit=limit):
                self.assertEqual([line for chunk in chunks for line in chunk.split("\n") if line], lines)
                self.assertTrue(all(len(c) <= limit for c in chunks), chunks)
                self.assertFalse([c for c in chunks if c.startswith(" ")], "공고 중간에서 끊겼습니다")
                ends = [[line for line in c.split("\n") if line][-1] for c in chunks]
                self.assertFalse([e for e in ends if e.startswith("<b>") or e == cr.SECTION_RULE],
                                 "구분선이나 섹션 제목이 메시지 끝에 혼자 남았습니다")

    def test_a_notice_longer_than_the_limit_is_still_split_by_lines(self):
        text = "<b>제목</b>\n• 단지\n   " + "가" * 30 + "\n   " + "나" * 30
        chunks = cr.split_message(text, limit=40)
        self.assertTrue(all(len(c) <= 40 for c in chunks), chunks)
        self.assertEqual("\n".join(chunks), text)

    def test_line_longer_than_limit_is_cut_without_empty_chunks(self):
        for text in ("x" * 50 + "\nshort", "aaa\n" + "y" * 45 + "\nbbb"):
            chunks = cr.split_message(text, limit=20)
            self.assertTrue(all(chunks), chunks)
            self.assertTrue(all(len(c) <= 20 for c in chunks), chunks)
            self.assertEqual("".join(chunks).replace("\n", ""), text.replace("\n", ""))


class HttpGetRetryTest(unittest.TestCase):
    def test_retries_then_raises_without_sleeping_after_the_last_attempt(self):
        with mock.patch("urllib.request.urlopen", side_effect=OSError("down")) as urlopen, \
                mock.patch("time.sleep") as sleep:
            with self.assertRaises(OSError):
                cr.http_get("https://example.invalid")
        self.assertEqual(urlopen.call_count, 3)
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [2, 4])

    def test_error_responses_are_closed_and_the_last_one_is_raised(self):
        bodies = [io.BytesIO(b"denied") for _ in range(3)]
        errors = [urllib.error.HTTPError("https://example.invalid", code, "Forbidden", {}, body)
                  for code, body in zip((500, 502, 403), bodies)]
        with mock.patch("urllib.request.urlopen", side_effect=errors), mock.patch("time.sleep"):
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                cr.http_get("https://example.invalid")
        self.assertEqual((ctx.exception.code, str(ctx.exception)), (403, "HTTP Error 403: Forbidden"))
        self.assertEqual([body.closed for body in bodies], [True, True, True])


    def test_params_go_into_the_query_string_and_the_body_is_decoded(self):
        resp = mock.MagicMock()
        resp.__enter__.return_value.read.return_value = "응답".encode("utf-8")
        with mock.patch("urllib.request.urlopen", return_value=resp) as urlopen, mock.patch("time.sleep") as sleep:
            body = cr.http_get("https://example.invalid/api", {"page": 1, "cond[RCRIT_PBLANC_DE::GTE]": "2026-11-01"})
        self.assertEqual(body, "응답")
        self.assertEqual(urlopen.call_args.args[0].full_url,
                         "https://example.invalid/api?page=1&cond%5BRCRIT_PBLANC_DE%3A%3AGTE%5D=2026-11-01")
        self.assertEqual(urlopen.call_count, 1)
        sleep.assert_not_called()


class BrokenBody(io.BytesIO):
    def read(self, *args):
        raise ConnectionResetError("끊김")


class PortalErrorTest(unittest.TestCase):
    XML = ("<OpenAPI_ServiceResponse><cmmMsgHeader><errMsg>SERVICE ERROR</errMsg>"
           "<returnAuthMsg>SERVICE_KEY_IS_NOT_REGISTERED_ERROR</returnAuthMsg>"
           "<returnReasonCode>30</returnReasonCode></cmmMsgHeader></OpenAPI_ServiceResponse>")
    REASON = "SERVICE_KEY_IS_NOT_REGISTERED_ERROR, 코드 30"

    def test_reads_the_reason_from_xml_and_json(self):
        as_json = json.dumps({"OpenAPI_ServiceResponse": {"cmmMsgHeader": {
            "errMsg": "SERVICE ERROR", "returnAuthMsg": "등록되지 않은 서비스키", "returnReasonCode": 30}}})
        self.assertEqual(cr.portal_error(self.XML), self.REASON)
        self.assertEqual(cr.portal_error(as_json), "등록되지 않은 서비스키, 코드 30")

    def test_missing_parts_are_left_out(self):
        self.assertEqual(cr.portal_error("<cmmMsgHeader><errMsg>A &amp; B</errMsg></cmmMsgHeader>"), "A & B")
        self.assertEqual(cr.portal_error("<cmmMsgHeader></cmmMsgHeader>"), "이유 없음")

    def test_other_answers_are_not_errors(self):
        for text in ('{"data": []}', "<html>점검 중</html>", ""):
            with self.subTest(text=text):
                self.assertEqual(cr.portal_error(text), "")

    def test_rejection_with_status_200_raises_with_the_reason(self):
        with mock.patch.object(cr, "http_get", return_value=self.XML):
            with self.assertRaises(ValueError) as ctx:
                cr.http_get_json("https://example.invalid")
        self.assertEqual(str(ctx.exception), "공공데이터포털이 요청을 거절했습니다 ({})".format(self.REASON))

    def test_rejection_with_an_error_status_keeps_the_status_and_adds_the_reason(self):
        body = io.BytesIO(self.XML.encode("utf-8"))
        error = urllib.error.HTTPError("https://example.invalid", 403, "Forbidden", {}, body)
        with mock.patch("urllib.request.urlopen", side_effect=error):
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                cr.http_get("https://example.invalid", retries=1)
        self.assertEqual(str(ctx.exception), "HTTP Error 403: Forbidden ({})".format(self.REASON))
        self.assertTrue(body.closed)

    def test_connection_lost_while_reading_the_reason_keeps_the_original_error(self):
        body = BrokenBody()
        error = urllib.error.HTTPError("https://example.invalid", 500, "Server Error", {}, body)
        with mock.patch("urllib.request.urlopen", side_effect=error):
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                cr.http_get("https://example.invalid", retries=1)
        self.assertEqual(str(ctx.exception), "HTTP Error 500: Server Error")


class FetchNoticesTest(unittest.TestCase):
    @staticmethod
    def notice(number, name, kind, posted):
        return {"HOUSE_MANAGE_NO": number, "PBLANC_NO": number, "HOUSE_NM": name,
                "HOUSE_DTL_SECD_NM": kind, "RCRIT_PBLANC_DE": posted}

    def test_full_page_means_there_is_another_page_to_read(self):
        pages = []

        def fake(url, params):
            if not url.endswith("/getAPTLttotPblancDetail"):
                return {"data": []}
            pages.append(params["page"])
            count = params["perPage"] if params["page"] == 1 else 1
            return {"data": [self.notice("{}-{}".format(params["page"], n), "단지", "민영", "2026-11-10")
                             for n in range(count)]}

        with mock.patch.object(cr, "http_get_json", side_effect=fake):
            rows = cr.fetch_notices("KEY", TODAY - timedelta(days=45))

        self.assertEqual(pages, [1, 2])
        self.assertEqual(len(rows), 301)
        self.assertEqual(len({r["_id"] for r in rows}), 301)

    def test_officetels_are_dropped_but_other_types_from_the_same_endpoint_stay(self):
        def fake(url, params):
            if not url.endswith("/getUrbtyOfctlLttotPblancDetail"):
                return {"data": []}
            return {"data": [self.notice("1", "A 오피스텔", "오피스텔", "2026-11-10"),
                             self.notice("2", "B 도시형", "도시형생활주택", "2026-11-10"),
                             self.notice("3", "C 민간임대", "민간임대", "2026-09-01")]}

        with mock.patch.object(cr, "http_get_json", side_effect=fake):
            rows = cr.fetch_notices("KEY", TODAY - timedelta(days=45))

        self.assertEqual([(r["_id"], r["HOUSE_NM"]) for r in rows], [("오피스텔 등:2:2", "B 도시형")])


class FetchNoticesRetryingTest(unittest.TestCase):
    APT = {"_type": "APT"}
    OTHER = {"_type": "임의공급"}

    def run_with(self, responses, waits=(300, 300)):
        with mock.patch.object(cr, "fetch_notices", side_effect=responses) as fetch, \
                mock.patch("time.sleep") as sleep, contextlib.redirect_stdout(io.StringIO()):
            rows = cr.fetch_notices_retrying("KEY", TODAY, waits=waits)
        return rows, fetch.call_count, [call.args[0] for call in sleep.call_args_list]

    def test_apt_on_first_try_is_not_refetched(self):
        self.assertEqual(self.run_with([[self.APT]]), ([self.APT], 1, []))

    def test_empty_apt_is_refetched_until_it_comes_back(self):
        rows, calls, sleeps = self.run_with([[self.OTHER], [self.OTHER, self.APT]])
        self.assertEqual((rows, calls, sleeps), ([self.OTHER, self.APT], 2, [300]))

    def test_gives_up_after_the_last_wait_and_returns_what_it_has(self):
        rows, calls, sleeps = self.run_with([[self.OTHER]] * 3)
        self.assertEqual((rows, calls, sleeps), ([self.OTHER], 3, [300, 300]))

    def test_no_waits_means_a_single_fetch(self):
        self.assertEqual(self.run_with([[self.OTHER]], waits=()), ([self.OTHER], 1, []))


class LookupEachTest(unittest.TestCase):
    @staticmethod
    def lookup_failing_on(bad, calls):
        def lookup(row):
            calls.append(row)
            if row in bad:
                raise OSError("down")
        return lookup

    def test_scattered_failures_do_not_stop_the_rest(self):
        calls = []
        failed = cr.lookup_each(list(range(8)), self.lookup_failing_on({0, 1, 3, 4, 6}, calls))
        self.assertEqual(failed, 5)
        self.assertEqual(calls, list(range(8)))

    def test_consecutive_failures_skip_the_rest_and_count_them_as_failed(self):
        calls = []
        failed = cr.lookup_each(list(range(10)), self.lookup_failing_on({2, 3, 4}, calls))
        self.assertEqual(calls, [0, 1, 2, 3, 4])
        self.assertEqual(failed, 3 + 5)

    def test_outage_costs_only_a_few_requests(self):
        rows = [{"_type": "APT", "HOUSE_MANAGE_NO": str(n)} for n in range(40)]
        with mock.patch.object(cr, "http_get_json", side_effect=OSError("down")) as get:
            self.assertEqual(cr.attach_model_details("key", rows), 40)
        self.assertEqual(get.call_count, cr.DETAIL_FAILURE_LIMIT)
        self.assertNotIn("_special", rows[0])

    def test_special_counts_are_attached_when_lookups_succeed(self):
        rows = [{"_type": "APT", "HOUSE_MANAGE_NO": "1"}]
        body = {"data": [{"NWBB_HSHLDCO": 3, "NWWDS_HSHLDCO": 5}, {"NWBB_HSHLDCO": 2, "NWWDS_HSHLDCO": 0}]}
        with mock.patch.object(cr, "http_get_json", return_value=body):
            self.assertEqual(cr.attach_model_details("key", rows), 0)
        self.assertEqual(rows[0]["_special"], {"신생아": 5, "신혼": 5})
        self.assertEqual(rows[0]["_prices"], [])

    def test_only_the_special_supply_kinds_asked_for_are_counted(self):
        apt = {"data": [{"NWBB_HSHLDCO": 3, "NWWDS_HSHLDCO": 5, "LFE_FRST_HSHLDCO": 7, "MNYCH_HSHLDCO": 4,
                         "OLD_PARNTS_SUPORT_HSHLDCO": 1, "YGMN_HSHLDCO": 0, "INSTT_RECOMEND_HSHLDCO": 9},
                        {"NWBB_HSHLDCO": 2, "LFE_FRST_HSHLDCO": 1, "MNYCH_HSHLDCO": 2}]}
        rent = {"data": [{"SPSPLY_NEW_MRRG_HSHLDCO": 60, "SPSPLY_YGMN_HSHLDCO": 40, "SPSPLY_AGED_HSHLDCO": 10}]}

        def counted(row_type, body, *kinds):
            rows = [{"_type": row_type, "HOUSE_MANAGE_NO": "1"}]
            with mock.patch.object(cr, "http_get_json", return_value=body):
                cr.attach_model_details("key", rows, *kinds)
            return rows[0]["_special"]

        # 종류를 주지 않으면 지금처럼 신생아·신혼만 셉니다. 다른 특공 물량이 있어도 끼어들지 않습니다.
        self.assertEqual(counted("APT", apt), {"신생아": 5, "신혼": 5})
        self.assertEqual(counted("공공지원 민간임대", rent), {"신혼": 60})
        self.assertEqual(counted("APT", apt, ("생애최초", "다자녀", "노부모", "청년", "고령자")),
                         {"생애최초": 8, "다자녀": 6, "노부모": 1, "청년": 0})
        self.assertEqual(counted("공공지원 민간임대", rent, ("신생아", "청년", "고령자")), {"청년": 40, "고령자": 10})

    def test_leftover_units_get_prices_without_family_quotas(self):
        rows = [{"_type": "임의공급", "HOUSE_MANAGE_NO": "1"}, {"_type": "무순위·잔여", "HOUSE_MANAGE_NO": "2"}]
        bodies = {"getOPTLttotPblancMdl": {"data": [{"HOUSE_TY": "059.9892B", "LTTOT_TOP_AMOUNT": "36,800"}]},
                  "getRemndrLttotPblancMdl": {"data": [{"HOUSE_TY": "059.8670A", "LTTOT_TOP_AMOUNT": "41668",
                                                        "SUPLY_AR": "79.4728"}]}}
        with mock.patch.object(cr, "http_get_json", side_effect=lambda url, params: bodies[url.rsplit("/", 1)[1]]):
            self.assertEqual(cr.attach_model_details("key", rows), 0)
        self.assertEqual([(r["_prices"], r["_special"]) for r in rows],
                         [([(59, 36800, None)], {}), ([(59, 41668, 24)], {})])
        self.assertFalse(cr.has_family_quota(rows[0]))

    def test_top_prices_are_attached_per_floor_area(self):
        rows = [{"_type": "APT", "HOUSE_MANAGE_NO": "1"}]
        body = {"data": [{"HOUSE_TY": "084.9409A", "LTTOT_TOP_AMOUNT": "182700", "SUPLY_AR": "110.9884"},
                         {"HOUSE_TY": "084.9708B", "LTTOT_TOP_AMOUNT": "178500", "SUPLY_AR": "115.3774"},
                         {"HOUSE_TY": "059.9800", "LTTOT_TOP_AMOUNT": 98000},
                         {"HOUSE_TY": "101.2000", "LTTOT_TOP_AMOUNT": ""},
                         {"HOUSE_TY": None, "LTTOT_TOP_AMOUNT": "50000"}]}
        with mock.patch.object(cr, "http_get_json", return_value=body):
            cr.attach_model_details("key", rows)
        self.assertEqual(rows[0]["_prices"], [(59, 98000, None), (84, 182700, 34)])

    def test_top_prices_keep_one_entry_when_different_floor_areas_round_to_the_same_pyeong(self):
        models = [{"HOUSE_TY": "042.7600C", "LTTOT_TOP_AMOUNT": "66100", "SUPLY_AR": "69.8670"},
                  {"HOUSE_TY": "043.2110D", "LTTOT_TOP_AMOUNT": "68700", "SUPLY_AR": "70.6039"},
                  {"HOUSE_TY": "059.9800A", "LTTOT_TOP_AMOUNT": "98000", "SUPLY_AR": "82.1000"}]
        prices = cr.top_prices(models)
        self.assertEqual(prices, [(43, 68700, 21), (59, 98000, 25)])
        self.assertEqual(cr.format_prices(prices), "21평 6.9억 · 25평 9.8억")
        # 더 비싼 쪽이 먼저 와도 결과가 같습니다.
        self.assertEqual(cr.top_prices(models[1::-1] + models[2:]), prices)

    def test_top_prices_do_not_merge_floor_areas_whose_pyeong_is_unknown_or_differs(self):
        self.assertEqual(cr.top_prices([{"HOUSE_TY": "072.2757", "LTTOT_TOP_AMOUNT": "71,185"},
                                        {"HOUSE_TY": "081.0413", "LTTOT_TOP_AMOUNT": "71,185"}]),
                         [(72, 71185, None), (81, 71185, None)])
        self.assertEqual(cr.top_prices([{"HOUSE_TY": "042.7600C", "LTTOT_TOP_AMOUNT": "66100", "SUPLY_AR": "69.8670"},
                                        {"HOUSE_TY": "043.2110D", "LTTOT_TOP_AMOUNT": "68700"},
                                        {"HOUSE_TY": "049.9000", "LTTOT_TOP_AMOUNT": "70000", "SUPLY_AR": "73.0000"}]),
                         [(42, 66100, 21), (43, 68700, None), (49, 70000, 22)])

    def test_top_prices_count_merged_pyeong_once_when_only_both_ends_are_shown(self):
        # 전용면적은 6개지만 49·50㎡가 모두 21평이라, 표시되는 평형은 5개입니다.
        models = [{"HOUSE_TY": "0{}.0000".format(size), "LTTOT_TOP_AMOUNT": str(amount), "SUPLY_AR": str(area)}
                  for size, amount, area in ((39, 40000, 56.2), (49, 50000, 69.0), (50, 52000, 70.0),
                                             (59, 60000, 82.6), (74, 75000, 102.5), (84, 85000, 115.7))]
        self.assertEqual(cr.format_prices(cr.top_prices(models)), "17평 4억 ~ 35평 8.5억 (평형 5개)")


class TelegramErrorTest(unittest.TestCase):
    @staticmethod
    def http_error(code, body):
        return urllib.error.HTTPError("https://api.telegram.org/botTOKEN/sendMessage",
                                      code, "Bad Request", {}, io.BytesIO(body))

    def test_rejection_reason_is_reported_without_the_token(self):
        body = json.dumps({"ok": False, "error_code": 400,
                           "description": "Bad Request: chat not found"}).encode("utf-8")
        with mock.patch("urllib.request.urlopen", side_effect=self.http_error(400, body)):
            with self.assertRaises(RuntimeError) as ctx:
                cr.send_telegram("TOKEN", "1", "hi")
        self.assertEqual(str(ctx.exception), "텔레그램 전송 실패: Bad Request: chat not found")

    def test_error_without_json_body_stays_an_http_error(self):
        errors = [self.http_error(502, b"<html>Bad Gateway</html>") for _ in range(3)]
        with mock.patch("urllib.request.urlopen", side_effect=errors), mock.patch("time.sleep"):
            with self.assertRaises(urllib.error.HTTPError):
                cr.http_post_json("https://example.invalid", {})


class HttpPostRetryTest(unittest.TestCase):
    URL = "https://api.telegram.org/botTOKEN/sendMessage"
    RESET = urllib.error.URLError(ConnectionResetError(104, "Connection reset by peer"))

    @staticmethod
    def response(body):
        resp = mock.MagicMock()
        resp.__enter__.return_value.read.return_value = json.dumps(body).encode("utf-8")
        return resp

    def test_dropped_connection_is_retried_until_it_goes_through(self):
        answers = [self.RESET, TimeoutError("timed out"), self.response({"ok": True})]
        with mock.patch("urllib.request.urlopen", side_effect=answers) as urlopen, \
                mock.patch("time.sleep") as sleep:
            self.assertEqual(cr.http_post_json(self.URL, {}), {"ok": True})
        self.assertEqual(urlopen.call_count, 3)
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [2, 4])

    def test_gives_up_after_the_last_attempt_without_sleeping_again(self):
        with mock.patch("urllib.request.urlopen", side_effect=self.RESET) as urlopen, \
                mock.patch("time.sleep") as sleep:
            with self.assertRaises(urllib.error.URLError):
                cr.http_post_json(self.URL, {})
        self.assertEqual(urlopen.call_count, 3)
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [2, 4])

    def test_rejection_from_the_server_is_not_retried(self):
        body = json.dumps({"ok": False, "description": "Bad Request: chat not found"}).encode("utf-8")
        error = urllib.error.HTTPError(self.URL, 400, "Bad Request", {}, io.BytesIO(body))
        with mock.patch("urllib.request.urlopen", side_effect=error) as urlopen, \
                mock.patch("time.sleep") as sleep:
            self.assertFalse(cr.http_post_json(self.URL, {})["ok"])
        self.assertEqual(urlopen.call_count, 1)
        sleep.assert_not_called()

    def server_error(self, code, body):
        return urllib.error.HTTPError(self.URL, code, "Server Error", {}, io.BytesIO(body))

    def test_server_error_is_retried_until_it_goes_through(self):
        answers = [self.server_error(502, b"<html>Bad Gateway</html>"),
                   self.server_error(500, b'{"ok": false, "description": "Internal Server Error"}'),
                   self.response({"ok": True})]
        with mock.patch("urllib.request.urlopen", side_effect=answers) as urlopen, \
                mock.patch("time.sleep") as sleep:
            self.assertEqual(cr.http_post_json(self.URL, {}), {"ok": True})
        self.assertEqual(urlopen.call_count, 3)
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [2, 4])

    def test_server_error_that_lasts_is_reported_with_telegrams_reason(self):
        answers = [self.server_error(500, b'{"ok": false, "description": "Internal Server Error"}')
                   for _ in range(3)]
        with mock.patch("urllib.request.urlopen", side_effect=answers) as urlopen, \
                mock.patch("time.sleep") as sleep:
            with self.assertRaises(RuntimeError) as ctx:
                cr.send_telegram("TOKEN", "1", "hi")
        self.assertEqual(str(ctx.exception), "텔레그램 전송 실패: Internal Server Error")
        self.assertEqual(urlopen.call_count, 3)
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [2, 4])

    def too_many_requests(self, retry_after=None):
        body = {"ok": False, "error_code": 429,
                "description": "Too Many Requests: retry after {}".format(retry_after)}
        if retry_after is not None:
            body["parameters"] = {"retry_after": retry_after}
        return urllib.error.HTTPError(self.URL, 429, "Too Many Requests", {},
                                      io.BytesIO(json.dumps(body).encode("utf-8")))

    def test_too_many_requests_waits_as_long_as_telegram_asks(self):
        answers = [self.too_many_requests(3), self.response({"ok": True})]
        with mock.patch("urllib.request.urlopen", side_effect=answers) as urlopen, \
                mock.patch("time.sleep") as sleep:
            self.assertEqual(cr.http_post_json(self.URL, {}), {"ok": True})
        self.assertEqual(urlopen.call_count, 2)
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [4])

    def test_too_many_requests_is_reported_when_the_wait_is_long_or_missing(self):
        for retry_after in (cr.RETRY_AFTER_MAX + 1, None, "soon", True):
            with self.subTest(retry_after=retry_after):
                with mock.patch("urllib.request.urlopen",
                                side_effect=[self.too_many_requests(retry_after)]) as urlopen, \
                        mock.patch("time.sleep") as sleep:
                    with self.assertRaises(RuntimeError) as ctx:
                        cr.send_telegram("TOKEN", "1", "hi")
                self.assertEqual(str(ctx.exception),
                                 "텔레그램 전송 실패: Too Many Requests: retry after {}".format(retry_after))
                self.assertEqual(urlopen.call_count, 1)
                sleep.assert_not_called()

    def test_report_still_goes_out_when_the_first_connection_drops(self):
        with mock.patch("urllib.request.urlopen", side_effect=[self.RESET, self.response({"ok": True})]), \
                mock.patch("time.sleep"):
            cr.send_telegram("TOKEN", "1", "hi")


class GetChatIdTest(unittest.TestCase):
    @staticmethod
    def http_error(code):
        # 본문 없이(None) 만들면 파이썬 3.9에서는 close()가 KeyError를 냅니다. 실제 응답처럼 본문을 줍니다.
        return urllib.error.HTTPError("https://api.telegram.org/botTOKEN/getUpdates",
                                      code, "error", {}, io.BytesIO(b""))

    def test_rejected_token_exits_with_a_hint_instead_of_a_traceback(self):
        for code in (401, 404):
            with self.subTest(code=code), \
                    mock.patch.object(cr, "http_get_json", side_effect=self.http_error(code)):
                with self.assertRaises(SystemExit) as ctx:
                    cr.cmd_get_chat_id({"TELEGRAM_BOT_TOKEN": "TOKEN"})
                self.assertIn("TELEGRAM_BOT_TOKEN", str(ctx.exception))
                self.assertNotIn("botTOKEN", str(ctx.exception))

    def test_other_http_errors_are_raised(self):
        with mock.patch.object(cr, "http_get_json", side_effect=self.http_error(502)):
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                cr.cmd_get_chat_id({"TELEGRAM_BOT_TOKEN": "TOKEN"})
        ctx.exception.close()

    def test_lists_chats_that_messaged_the_bot(self):
        body = {"result": [{"message": {"chat": {"id": 42, "first_name": "Soo", "last_name": "Lee"}}},
                           {"channel_post": {"chat": {"id": -100, "title": "가족방"}}}]}
        out = io.StringIO()
        with mock.patch.object(cr, "http_get_json", return_value=body), contextlib.redirect_stdout(out):
            cr.cmd_get_chat_id({"TELEGRAM_BOT_TOKEN": "TOKEN"})
        self.assertEqual(out.getvalue(), "chat_id: 42  (Soo Lee)\nchat_id: -100  (가족방)\n")

    def test_no_messages_yet_tells_the_user_to_message_the_bot_first(self):
        out = io.StringIO()
        with mock.patch.object(cr, "http_get_json", return_value={"result": [{"edited_message": {}}]}), \
                contextlib.redirect_stdout(out):
            cr.cmd_get_chat_id({"TELEGRAM_BOT_TOKEN": "TOKEN"})
        self.assertEqual(out.getvalue(), "아직 수신된 메시지가 없습니다. 텔레그램에서 봇에게 아무 메시지나 보낸 뒤 다시 실행하세요.\n")

    def test_missing_token_exits_before_any_request(self):
        with mock.patch.object(cr, "http_get_json") as get:
            with self.assertRaises(SystemExit) as ctx:
                cr.cmd_get_chat_id({})
        self.assertEqual(str(ctx.exception), ".env에 TELEGRAM_BOT_TOKEN을 먼저 넣어주세요.")
        get.assert_not_called()


class MissingConfigTest(unittest.TestCase):
    MISSING = ["CHEONGYAK_SERVICE_KEY", "TELEGRAM_CHAT_ID"]

    def test_points_at_the_env_file_locally(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(cr.missing_config_message(self.MISSING),
                             "[설정 필요] .env에 다음 값이 비어 있습니다: CHEONGYAK_SERVICE_KEY, TELEGRAM_CHAT_ID")

    def test_points_at_repository_secrets_on_github_actions(self):
        with mock.patch.dict(os.environ, {"GITHUB_ACTIONS": "true"}, clear=True):
            message = cr.missing_config_message(self.MISSING)
        self.assertTrue(message.startswith("::error title=청약 리포트 설정::"))
        self.assertIn("레포 Secrets에 다음 값이 없습니다: CHEONGYAK_SERVICE_KEY, TELEGRAM_CHAT_ID.", message)
        self.assertNotIn(".env", message)
        self.assertNotIn("\n", message)


class ParseArgsTest(unittest.TestCase):
    def test_no_option_sends_the_report(self):
        args = cr.parse_args([])
        self.assertFalse(args.dry_run or args.get_chat_id or args.test)

    def test_known_options(self):
        self.assertTrue(cr.parse_args(["--dry-run"]).dry_run)
        self.assertTrue(cr.parse_args(["--get-chat-id"]).get_chat_id)
        self.assertTrue(cr.parse_args(["--test"]).test)

    def test_unknown_or_conflicting_options_exit_instead_of_sending(self):
        for argv in (["--dryrun"], ["--dry"], ["extra"], ["--dry-run", "--test"]):
            with self.subTest(argv=argv), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as ctx:
                    cr.parse_args(argv)
                self.assertEqual(ctx.exception.code, 2)


class LoadConfigTest(unittest.TestCase):
    def test_env_file_and_environment_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = Path(tmp) / ".env"
            env.write_text("# 주석\n"
                           "CHEONGYAK_SERVICE_KEY='abc=='\n"
                           'TELEGRAM_CHAT_ID="123"\n'
                           "AREA_FILTER = 서울,경기\n"
                           "잘못된 줄\n", encoding="utf-8")
            with mock.patch.object(cr, "ENV_PATH", env), \
                    mock.patch.dict(os.environ, {"TELEGRAM_CHAT_ID": "999"}, clear=True):
                cfg = cr.load_config()
        self.assertEqual(cfg, {"CHEONGYAK_SERVICE_KEY": "abc==", "TELEGRAM_CHAT_ID": "999",
                               "AREA_FILTER": "서울,경기"})

    def test_whitespace_around_environment_values_is_dropped(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = Path(tmp) / ".env"
            env.write_text("AREA_FILTER=서울\n", encoding="utf-8")
            with mock.patch.object(cr, "ENV_PATH", env), \
                    mock.patch.dict(os.environ, {"CHEONGYAK_SERVICE_KEY": "abc==\n", "SHOW_SECOND_RANK": " true ",
                                                 "AREA_FILTER": " \n"}, clear=True):
                cfg = cr.load_config()
        # 공백뿐인 값은 비어 있는 것과 같아서 .env 값을 덮어쓰지 않습니다.
        self.assertEqual(cfg, {"CHEONGYAK_SERVICE_KEY": "abc==", "SHOW_SECOND_RANK": "true", "AREA_FILTER": "서울"})


LH_NAME = '▪️ <b><a href="https://apply.lh.or.kr/notice">화성동탄 행복주택</a></b>'
LH_LINE = LH_NAME + "\n   경기 · LH 행복주택\n   📅 일반 11/13(금)~11/14(토)"
# SH 공고명의 "입주자 모집 공고"는 지웁니다.
SH_LINE = ('▪️ <b><a href="https://www.i-sh.co.kr/app/lay2/program/S1T294C297/www/brd/m_247/view.do'
           '?multi_itm_seq=1&amp;seq=301">고덕강일</a></b>\n   서울 · SH 분양')
APT_NAME = '▪️ <b><a href="https://www.applyhome.co.kr/x">테스트자이</a></b>'
APT_LINE = (APT_NAME + "\n   서울 · 민영 1,024세대 · 분상제\n"
            "   📅 특공 11/20 → 1순위 11/23 → 발표 12/2\n"
            "   💰 25평 9.8억 · 34평 13.2억\n"
            "   👶 신생아 3 · 신혼 5")
# 오늘·내일 섹션에 처음 나올 때는 그 섹션에 해당하는 접수 단계가 굵게 나옵니다.
LH_DUE_LINE = LH_LINE.replace("일반 11/13(금)~11/14(토)", "<b>일반 11/13(금)~11/14(토)</b>")
# 앞 섹션에 이미 나온 공고는 한 줄로 줄어듭니다.
LH_REPEAT = LH_NAME + " — 일반 11/13(금)~11/14(토)"
# 특공 예정 섹션에서는 가장 이른 접수 단계 뒤에 남은 날이 붙습니다.
APT_REPEAT = APT_NAME + " — 특공 11/20(금) D-7 · 1순위 11/23(월)"
APT_FAMILY_LINE = APT_LINE.replace("특공 11/20 →", "특공 11/20 D-7 →")
RULE = "\n\n" + cr.SECTION_RULE + "\n"
FIRST_REPORT = ("🏠 <b>청약 데일리 리포트</b> · 11/13(금)\n"
                "🆕 새 공고 3 · 👶 특공 1 · 📬 오늘 1 · ⏰ 마감 1" + RULE + RULE.join([
                    "<b>🆕 새로 올라온 공고 (어제~오늘)</b>\n\n" + "\n\n".join([APT_LINE, LH_LINE, SH_LINE]),
                    "<b>👶 신생아·신혼 특공 접수 예정 (14일 내)</b>\n\n" + APT_REPEAT,
                    "<b>📬 오늘 접수 (시작·마감)</b>\n\n" + LH_REPEAT,
                    "<b>⏰ 내일 마감</b>\n\n" + LH_REPEAT,
                ]))


class MainTest(unittest.TestCase):
    """main()을 처음부터 끝까지 돌립니다. 네트워크만 가짜이고 조회·필터·리포트·기록은 실제 코드를 탑니다."""

    ENV = {"CHEONGYAK_SERVICE_KEY": "KEY", "TELEGRAM_BOT_TOKEN": "TOKEN", "TELEGRAM_CHAT_ID": "42",
           "AREA_FILTER": "서울,경기,인천"}
    APT = {
        "HOUSE_MANAGE_NO": "2026000101", "PBLANC_NO": "2026000101", "HOUSE_NM": "테스트자이",
        "HOUSE_SECD_NM": "APT", "HOUSE_DTL_SECD_NM": "민영", "SUBSCRPT_AREA_CODE_NM": "서울",
        "RCRIT_PBLANC_DE": "2026-11-12", "TOT_SUPLY_HSHLDCO": 1024,
        "SPSPLY_RCEPT_BGNDE": "2026-11-20", "SPSPLY_RCEPT_ENDDE": "2026-11-20",
        "GNRL_RNK1_CRSPAREA_RCPTDE": "2026-11-23", "GNRL_RNK1_CRSPAREA_ENDDE": "2026-11-23",
        "GNRL_RNK2_CRSPAREA_RCPTDE": "2026-11-24", "GNRL_RNK2_CRSPAREA_ENDDE": "2026-11-24",
        "PRZWNER_PRESNATN_DE": "20261202", "PARCPRC_ULS_AT": "Y", "PBLANC_URL": "https://www.applyhome.co.kr/x",
    }
    LH = {
        "PAN_ID": "2015122300012345", "CNP_CD_NM": "경기도", "PAN_NM": "화성동탄 행복주택",
        "AIS_TP_CD_NM": "행복주택", "PAN_NT_ST_DT": "2026.11.12", "CLSG_DT": "2026.11.14",
        "DTL_URL": "https://apply.lh.or.kr/notice", "UPP_AIS_TP_CD": "06",
    }
    LH_SCHEDULE = [{"HS_SBSC_ACP_TRG_CD_NM": "일반공급", "ACP_DTTM": "2026.11.13 10:00 ~ 2026.11.14 17:00"}]
    SEEN = {"APT:2026000101:2026000101": "2026-11-13", "LH:2015122300012345": "2026-11-13",
            "SH:1:301": "2026-11-13"}

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.seen_path = Path(tmp.name) / ".state" / "seen.json"
        self.down = set()  # 응답하지 않는 것으로 칠 출처입니다: "applyhome", "lh", "sh-1"(분양), "sh-2"(임대)
        # 응답은 하지만 비정상인 것으로 칠 조회입니다: "apt-empty", "model", "lh-empty", "lh-detail"
        # "no-family"는 주택형 조회에서 신생아·신혼 물량만 0으로 돌려줍니다(생애최초·다자녀 물량은 그대로).
        self.broken = set()
        self.lh_list = [self.LH]
        self.posts = []
        patchers = [
            mock.patch.object(cr, "ENV_PATH", Path(tmp.name) / ".env"),
            mock.patch.object(cr, "SEEN_PATH", self.seen_path),
            mock.patch.object(cr, "today_kst", return_value=TODAY),
            mock.patch.object(cr, "http_post_json", side_effect=self.fake_post),
            mock.patch("urllib.request.urlopen",
                       side_effect=AssertionError("테스트가 실제 네트워크를 호출했습니다")),
        ]
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch.object(cr, "http_get", side_effect=self.fake_get)
        self.http_get = patcher.start()
        self.addCleanup(patcher.stop)

    def fake_get(self, url, params=None, retries=3):
        params = params or {}
        if url.startswith(cr.API_BASE):
            if "applyhome" in self.down:
                raise OSError("청약홈 응답 없음")
            endpoint = url.rsplit("/", 1)[1]
            if endpoint == "getAPTLttotPblancDetail":
                return json.dumps({"data": [] if "apt-empty" in self.broken else [self.APT]})
            if endpoint == "getAPTLttotPblancMdl":
                if "model" in self.broken:
                    raise OSError("주택형 응답 없음")
                family = 0 if "no-family" in self.broken else 1  # 신생아·신혼 물량이 없는 단지로 칠 때 0입니다.
                return json.dumps({"data": [
                    {"HOUSE_TY": "059.9800A", "LTTOT_TOP_AMOUNT": "98000", "SUPLY_AR": "81.0969",
                     "NWBB_HSHLDCO": family, "NWWDS_HSHLDCO": 2 * family, "LFE_FRST_HSHLDCO": 4, "MNYCH_HSHLDCO": 6},
                    {"HOUSE_TY": "084.9409A", "LTTOT_TOP_AMOUNT": "132000", "SUPLY_AR": "111.3570",
                     "NWBB_HSHLDCO": 2 * family, "NWWDS_HSHLDCO": 3 * family, "LFE_FRST_HSHLDCO": 3, "MNYCH_HSHLDCO": 0},
                    {"HOUSE_TY": "084.9708B", "LTTOT_TOP_AMOUNT": "128500", "NWBB_HSHLDCO": 0, "NWWDS_HSHLDCO": 0},
                ]})
            return json.dumps({"data": []})
        if url == cr.LH_LIST_URL:
            if "lh" in self.down:
                raise OSError("timed out")
            rows = self.lh_list if params["UPP_AIS_TP_CD"] == "06" and "lh-empty" not in self.broken else []
            return json.dumps([{"dsSch": [{}]}, {"dsList": rows}])
        if url == cr.LH_DETAIL_URL:
            if "lh-detail" in self.broken:
                raise OSError("상세 응답 없음")
            return json.dumps([{"dsSplScdl": self.LH_SCHEDULE}, {"dsEtcInfo": []}])
        if url == cr.SH_BOARD_URL.format("list"):
            if "sh-" + params["multi_itm_seq"] in self.down:
                raise OSError("게시판 응답 없음")
            title = "고덕강일 입주자 모집 공고" if params["multi_itm_seq"] == "1" else "임대료 납부 안내"
            return "<table><tbody>{}</tbody></table>".format(ParseShBoardTest.tr("301", title, "2026-11-12"))
        raise AssertionError("예상하지 못한 주소입니다: " + url)

    def fake_post(self, url, payload):
        self.posts.append((url, payload))
        return {"ok": True}

    def run_main(self, *argv, **env):
        out = io.StringIO()
        with mock.patch.object(sys, "argv", ["cheongyak_report.py"] + list(argv)), \
                mock.patch.dict(os.environ, dict(self.ENV, **env), clear=True), \
                contextlib.redirect_stdout(out):
            cr.main()
        return out.getvalue()

    def saved_seen(self):
        return json.loads(self.seen_path.read_text(encoding="utf-8"))

    def test_sends_the_report_and_records_the_notices(self):
        out = self.run_main()

        self.assertEqual(len(self.posts), 1)
        url, payload = self.posts[0]
        self.assertEqual(url, "https://api.telegram.org/botTOKEN/sendMessage")
        self.assertEqual((payload["chat_id"], payload["parse_mode"]), ("42", "HTML"))
        self.assertEqual(payload["text"], FIRST_REPORT)
        self.assertEqual(self.saved_seen(), self.SEEN)
        self.assertEqual(out, "2026-11-13 리포트 전송 완료 (공고 3건 조회)\n"
                              "리포트 내용: 새 공고 3건 · 특공 예정 1건 · 오늘 접수 1건 · 내일 마감 1건\n")

    def test_dry_run_prints_without_sending_or_recording(self):
        self.assertEqual(self.run_main("--dry-run"), FIRST_REPORT + "\n")
        self.assertEqual(self.posts, [])
        self.assertFalse(self.seen_path.exists())

    def test_next_run_does_not_repeat_notices_already_reported(self):
        self.run_main()
        out = self.run_main()

        text = self.posts[1][1]["text"]
        self.assertNotIn("🆕", text)
        self.assertIn("<b>👶 신생아·신혼 특공 접수 예정 (14일 내)</b>\n\n" + APT_FAMILY_LINE, text)
        self.assertIn("<b>📬 오늘 접수 (시작·마감)</b>\n\n" + LH_DUE_LINE, text)
        self.assertTrue(text.endswith("<b>⏰ 내일 마감</b>\n\n" + LH_REPEAT))
        self.assertIn("리포트 내용: 특공 예정 1건 · 오늘 접수 1건 · 내일 마감 1건\n", out)

    def test_failed_optional_source_becomes_a_warning(self):
        self.down = {"lh"}

        out = self.run_main()

        text = self.posts[0][1]["text"]
        self.assertNotIn("화성동탄", text)
        self.assertIn(APT_LINE, text)
        self.assertTrue(text.endswith("\n\n⚠️ LH 조회 실패: timed out"))
        self.assertTrue(out.endswith("⚠️ LH 조회 실패: timed out\n"))
        self.assertEqual(sorted(self.saved_seen()), ["APT:2026000101:2026000101", "SH:1:301"])

    def test_quiet_day_is_sent_unless_send_when_empty_is_false(self):
        out = self.run_main(AREA_FILTER="부산", SEND_WHEN_EMPTY="false")
        self.assertEqual(self.posts, [])
        self.assertEqual(out, "새 소식 없음, 전송 생략 (SEND_WHEN_EMPTY=false)\n")
        self.assertEqual(self.saved_seen(), {})

        self.run_main(AREA_FILTER="부산")
        self.assertEqual(self.posts[0][1]["text"], "🏠 <b>청약 데일리 리포트</b> · 11/13(금)\n\n"
                                                   "오늘은 새로운 공고·접수 소식이 없습니다.")

    def test_quiet_day_with_a_warning_is_sent_even_when_send_when_empty_is_false(self):
        out = self.run_main(AREA_FILTER="부산,서을", SEND_WHEN_EMPTY="false")

        warning = "⚠️ AREA_FILTER에서 알 수 없는 지역: 서을 (예: 서울,경기,인천)"
        self.assertEqual([payload["text"] for _, payload in self.posts],
                         ["🏠 <b>청약 데일리 리포트</b> · 11/13(금)\n\n"
                          "오늘은 새로운 공고·접수 소식이 없습니다.\n\n" + warning])
        self.assertEqual(out, "2026-11-13 리포트 전송 완료 (공고 0건 조회)\n"
                              "리포트 내용: 소식 없음\n" + warning + "\n")

    def test_report_is_sent_without_a_sound_only_in_quiet_hours(self):
        # 0-24는 하루 종일이라 실행 시각과 상관없이 조용한 시간대입니다.
        out = self.run_main(QUIET_HOURS="0-24")
        self.assertIs(self.posts[0][1]["disable_notification"], True)
        self.assertEqual(self.posts[0][1]["text"], FIRST_REPORT)
        self.assertTrue(out.endswith("조용한 시간대라 알림 없이 보냈습니다 (QUIET_HOURS=0-24)\n"))

        out = self.run_main()
        self.assertNotIn("disable_notification", self.posts[1][1])
        self.assertNotIn("조용한 시간대", out)

    def test_unreadable_quiet_hours_becomes_a_warning_and_the_sound_stays_on(self):
        out = self.run_main(QUIET_HOURS="밤 11시")

        self.assert_warned(out, "QUIET_HOURS를 읽을 수 없습니다: 밤 11시 (예: 23-7)")
        self.assertNotIn("disable_notification", self.posts[0][1])

    def test_excluded_types_are_left_out_of_the_report_and_the_record(self):
        out = self.run_main(EXCLUDE_TYPES="LH, sh")

        self.assertEqual(self.posts[0][1]["text"], "🏠 <b>청약 데일리 리포트</b> · 11/13(금)\n🆕 새 공고 1 · 👶 특공 1" + RULE + RULE.join([
            "<b>🆕 새로 올라온 공고 (어제~오늘)</b>\n\n" + APT_LINE,
            "<b>👶 신생아·신혼 특공 접수 예정 (14일 내)</b>\n\n" + APT_REPEAT,
        ]))
        self.assertEqual(sorted(self.saved_seen()), ["APT:2026000101:2026000101"])
        self.assertEqual(out, "2026-11-13 리포트 전송 완료 (공고 1건 조회)\n"
                              "리포트 내용: 새 공고 1건 · 특공 예정 1건\n")

    def test_excluding_one_type_keeps_the_others(self):
        self.run_main(EXCLUDE_TYPES="민영")

        text = self.posts[0][1]["text"]
        self.assertNotIn("테스트자이", text)
        self.assertIn("<b>🆕 새로 올라온 공고 (어제~오늘)</b>\n\n" + "\n\n".join([LH_LINE, SH_LINE]), text)

    def test_details_of_an_excluded_notice_are_not_looked_up(self):
        self.broken = {"model"}

        out = self.run_main(EXCLUDE_TYPES="민영")

        self.assertNotIn("getAPTLttotPblancMdl", [call.args[0].rsplit("/", 1)[1] for call in self.http_get.call_args_list])
        self.assertNotIn("⚠️", self.posts[0][1]["text"] + out)

    def test_types_are_excluded_after_lh_is_merged_into_applyhome(self):
        with mock.patch.object(cr, "merge_lh_into_applyhome", wraps=cr.merge_lh_into_applyhome) as merge:
            self.run_main(EXCLUDE_TYPES="LH")

        self.assertIn("LH", [row["_type"] for row in merge.call_args.args[0]])
        self.assertNotIn("화성동탄", self.posts[0][1]["text"])

    def test_other_special_supply_kinds_do_not_put_a_notice_in_the_upcoming_section_by_default(self):
        self.broken = {"no-family"}

        text = self.run_main("--dry-run")

        self.assertNotIn("👶", text)
        self.assertEqual(text.splitlines()[1], "🆕 새 공고 3 · 📬 오늘 1 · ⏰ 마감 1")

    def test_special_supply_kinds_asked_for_are_shown_and_pick_the_upcoming_section(self):
        chosen = self.run_main("--dry-run", SPECIAL_KINDS="생애최초, 신혼부부,신생아")
        self.assertEqual(chosen, FIRST_REPORT.replace("👶 신생아 3 · 신혼 5", "👶 신생아 3 · 신혼 5 · 생애최초 7").replace(
            "👶 신생아·신혼 특공 접수 예정", "👶 신생아·신혼·생애최초 특공 접수 예정") + "\n")

        self.broken = {"no-family"}
        only = self.run_main("--dry-run", SPECIAL_KINDS="다자녀")
        self.assertEqual(only, FIRST_REPORT.replace("👶 신생아 3 · 신혼 5", "👶 다자녀 6").replace(
            "👶 신생아·신혼 특공 접수 예정", "👶 다자녀 특공 접수 예정") + "\n")

    def test_unknown_special_supply_kind_becomes_a_warning(self):
        out = self.run_main(SPECIAL_KINDS="신혼,장애인")

        self.assert_warned(out, "SPECIAL_KINDS에서 알 수 없는 종류: 장애인 (쓸 수 있는 값: 신생아,신혼,생애최초,다자녀,노부모,청년,고령자)")
        text = self.posts[0][1]["text"]
        self.assertIn("   👶 신혼 5\n", text)
        self.assertIn("<b>👶 신혼 특공 접수 예정 (14일 내)</b>", text)

    def test_second_rank_date_is_shown_only_when_asked(self):
        self.assertNotIn("2순위", self.run_main("--dry-run"))
        self.assertNotIn("2순위", self.run_main("--dry-run", SHOW_SECOND_RANK="false"))

        shown = self.run_main("--dry-run", SHOW_SECOND_RANK="true")
        self.assertEqual(shown, FIRST_REPORT.replace("1순위 11/23 → 발표 12/2", "1순위 11/23 → 2순위 11/24 → 발표 12/2") + "\n")

    def test_second_run_of_the_day_is_skipped_only_when_asked(self):
        self.run_main(SKIP_IF_SENT_TODAY="true")
        calls = self.http_get.call_count

        out = self.run_main(SKIP_IF_SENT_TODAY="true")
        self.assertEqual(out, "2026-11-13 리포트는 이미 보냈습니다. 건너뜁니다 (SKIP_IF_SENT_TODAY=true)\n")
        self.assertEqual((len(self.posts), self.http_get.call_count), (1, calls))

        self.run_main()
        self.assertEqual(len(self.posts), 2)

    def test_skip_if_sent_today_ignores_yesterdays_record_and_dry_runs(self):
        self.seen_path.parent.mkdir()
        self.seen_path.with_name("last_sent").write_text("2026-11-12", encoding="utf-8")
        self.run_main(SKIP_IF_SENT_TODAY="true")
        self.assertEqual(len(self.posts), 1)
        self.assertIn("🏠", self.run_main("--dry-run", SKIP_IF_SENT_TODAY="true"))

    def test_quiet_day_without_sending_still_counts_as_handled(self):
        self.run_main(AREA_FILTER="부산", SEND_WHEN_EMPTY="false", SKIP_IF_SENT_TODAY="true")
        self.assertIn("이미 보냈습니다",
                      self.run_main(AREA_FILTER="부산", SKIP_IF_SENT_TODAY="true"))
        self.assertEqual(self.posts, [])

    def test_applyhome_failure_stops_the_run_without_sending_or_recording(self):
        self.down = {"applyhome"}
        with self.assertRaises(OSError):
            self.run_main()
        self.assertEqual(self.posts, [])
        self.assertFalse(self.seen_path.exists())

    def test_missing_setting_exits_before_any_request(self):
        with self.assertRaises(SystemExit) as ctx:
            self.run_main(TELEGRAM_CHAT_ID="")
        self.assertEqual(str(ctx.exception), "[설정 필요] .env에 다음 값이 비어 있습니다: TELEGRAM_CHAT_ID")
        self.assertEqual(self.http_get.call_count, 0)
        self.assertEqual(self.posts, [])

    def assert_warned(self, out, warning):
        """경고가 리포트 맨 아래와 실행 로그에 모두 남았는지 봅니다."""
        self.assertIn("\n\n⚠️ " + warning, self.posts[-1][1]["text"])
        self.assertIn("⚠️ " + warning + "\n", out)

    def test_unknown_area_in_the_filter_becomes_a_warning(self):
        out = self.run_main(AREA_FILTER="서울,경기,화성")

        self.assert_warned(out, "AREA_FILTER에서 알 수 없는 지역: 화성 (예: 서울,경기,인천)")
        self.assertIn(APT_LINE, self.posts[0][1]["text"])

    def test_no_apt_notices_at_all_becomes_a_warning_after_the_retries(self):
        self.broken = {"apt-empty"}

        with mock.patch("time.sleep") as sleep:
            out = self.run_main()

        self.assertEqual([call.args[0] for call in sleep.call_args_list], list(cr.APT_RETRY_WAITS))
        self.assert_warned(out, "청약홈 APT 공고가 0건입니다. API 응답을 확인해 주세요.")
        self.assertNotIn("테스트자이", self.posts[0][1]["text"])
        self.assertEqual(sorted(self.saved_seen()), ["LH:2015122300012345", "SH:1:301"])

    def test_failed_price_lookup_becomes_a_warning_and_the_notice_still_goes_out(self):
        self.broken = {"model"}

        out = self.run_main()

        self.assert_warned(out, "특공 세대수·분양가 조회 실패 1건")
        text = self.posts[0][1]["text"]
        self.assertIn("테스트자이", text)
        self.assertNotIn("💰", text)

    def test_failed_lh_schedule_lookup_becomes_a_warning_and_shows_the_closing_day(self):
        self.broken = {"lh-detail"}

        out = self.run_main()

        self.assert_warned(out, "LH 접수 일정 조회 실패 1건 (마감일만 표시)")
        text = self.posts[0][1]["text"]
        self.assertIn("화성동탄", text)
        self.assertNotIn("일반 11/13", text)

    def test_lh_notice_replaced_by_a_correction_is_shown_and_looked_up_once(self):
        original = dict(self.LH, PAN_DT="20261112")
        correction = dict(original, PAN_ID="2015122300012399", PAN_NM="[정정공고]" + self.LH["PAN_NM"],
                          PAN_NT_ST_DT="2026.11.13")
        self.lh_list = [correction]
        alone = self.run_main("--dry-run")
        self.http_get.reset_mock()
        self.lh_list = [original, correction]

        self.assertEqual(self.run_main("--dry-run"), alone)
        self.assertEqual(alone.count("화성동탄 행복주택"), FIRST_REPORT.count("화성동탄 행복주택"))
        details = [call for call in self.http_get.call_args_list if call.args[0] == cr.LH_DETAIL_URL]
        self.assertEqual(len(details), 1)
        self.run_main()
        self.assertIn("LH:2015122300012399", self.saved_seen())
        self.assertNotIn("LH:2015122300012345", self.saved_seen())

    def test_lh_answering_with_no_notices_is_reported_as_a_failed_source(self):
        self.broken = {"lh-empty"}

        out = self.run_main()

        self.assert_warned(out, "LH 조회 실패: 최근 {}일 공고가 0건입니다. 응답 형식을 확인해 주세요.".format(cr.LH_DAYS))
        self.assertIn(APT_LINE, self.posts[0][1]["text"])

    def test_one_failed_sh_board_does_not_hide_the_other(self):
        self.down = {"sh-2"}
        out = self.run_main()
        self.assert_warned(out, "SH 임대 조회 실패: 게시판 응답 없음")
        self.assertIn(SH_LINE, self.posts[0][1]["text"])

    def test_each_failed_sh_board_is_named(self):
        self.down = {"sh-1", "sh-2"}
        text = self.run_main("--dry-run")
        self.assertIn("\n⚠️ SH 분양 조회 실패: 게시판 응답 없음\n⚠️ SH 임대 조회 실패: 게시판 응답 없음", text)
        self.assertNotIn("고덕강일", text)
        self.assertIn(APT_LINE, text)

    def test_test_flag_sends_one_message_without_fetching_anything(self):
        out = self.run_main("--test")

        self.assertEqual([payload["text"] for _, payload in self.posts], ["✅ 청약 리포트 봇 연결 테스트 성공!"])
        self.assertEqual(out, "테스트 메시지를 보냈습니다.\n")
        self.assertEqual(self.http_get.call_count, 0)
        self.assertFalse(self.seen_path.exists())

    def test_test_flag_needs_the_token_and_the_chat_id(self):
        with self.assertRaises(SystemExit) as ctx:
            self.run_main("--test", TELEGRAM_CHAT_ID="")
        self.assertEqual(str(ctx.exception), ".env에 TELEGRAM_BOT_TOKEN과 TELEGRAM_CHAT_ID를 먼저 넣어주세요.")
        self.assertEqual(self.posts, [])

    def test_get_chat_id_flag_only_looks_up_chats(self):
        with mock.patch.object(cr, "cmd_get_chat_id") as lookup:
            self.run_main("--get-chat-id", CHEONGYAK_SERVICE_KEY="")

        self.assertEqual(lookup.call_args.args[0]["TELEGRAM_BOT_TOKEN"], "TOKEN")
        self.assertEqual((self.http_get.call_count, self.posts), (0, []))

    def notify(self, *argv, **env):
        with mock.patch.object(sys, "argv", ["cheongyak_report.py"] + list(argv)), \
                mock.patch.dict(os.environ, dict(self.ENV, **env), clear=True):
            cr.notify_failure(OSError("<청약홈> 응답 없음"))

    def test_failure_notice_names_the_error_and_links_the_run_log(self):
        self.notify(GITHUB_RUN_ID="123", GITHUB_REPOSITORY="me/cheongyak-bot")
        self.assertEqual(self.posts[0][1]["text"],
                         "❗ <b>청약 리포트 생성 실패</b>\nOSError: &lt;청약홈&gt; 응답 없음\n"
                         '<a href="https://github.com/me/cheongyak-bot/actions/runs/123">실행 로그</a>')

    def test_failure_notice_is_silent_in_quiet_hours_too(self):
        self.notify(QUIET_HOURS="0-24")
        self.notify(QUIET_HOURS="엉뚱한 값")
        self.assertEqual([payload.get("disable_notification") for _, payload in self.posts], [True, None])

    def test_failure_notice_is_skipped_on_dry_run_or_without_a_chat(self):
        self.notify("--dry-run")
        self.notify(TELEGRAM_CHAT_ID="")
        self.assertEqual(self.posts, [])

    def test_failure_notice_that_cannot_be_sent_does_not_hide_the_original_error(self):
        with mock.patch.object(cr, "http_post_json", side_effect=OSError("텔레그램 응답 없음")) as post:
            self.notify()
        self.assertEqual(post.call_count, 1)


if __name__ == "__main__":
    unittest.main()
