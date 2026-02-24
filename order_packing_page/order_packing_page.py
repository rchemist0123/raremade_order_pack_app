import reflex as rx
import polars as pl
import datetime
from io import BytesIO
from pydantic import BaseModel
import math
import asyncio
from typing import List, Dict, Any
from .function import (
    get_token,
    get_order_detail,
    get_order_list,
    # dispatch_product_orders,
    dispatch_batch_api,
)

# ⚠️ 여기에 실제 키 값을 입력하세요
CLIENT_ID = "4HAilCNyu8vtgrveB51yzd"
CLIENT_SECRET = "$2a$04$Wcvr5Yjd7hwjO5BQ4tdkQO"


def data_upload() -> rx.Component:
    """드래그 앤 드롭 스타일의 파일 업로드 UI"""
    return rx.vstack(
        rx.upload(
            rx.vstack(
                rx.icon(
                    tag="cloud-upload",  # Lucide 아이콘 기준 (버전에 따라 이름 확인 필요)
                    size=30,
                    color="#2563eb",
                    margin_bottom="0.5rem",
                ),
                rx.hstack(
                    rx.text(
                        "Click to upload",
                        font_weight="bold",
                        color="#1d4ed8",
                    ),
                    rx.text(
                        "or drag & drop",
                        color="#4b5563",
                    ),
                    font_size="0.875rem",
                    spacing="1",
                ),
                rx.text(
                    "Excel files (.xlsx, .xls)",
                    font_size="0.75rem",
                    color="#6b7280",
                    margin_top="0.25rem",
                ),
                align_items="center",
                justify_content="center",
                text_align="center",
                width="100%",
                height="100%",
            ),
            id="upload_tracking",  # [중요] 기존 State 로직과 ID 일치
            multiple=False,  # 단일 파일 처리
            max_files=1,
            accept={".xlsx": [".xlsx"], ".xls": [".xls"]},
            on_drop=State.handle_upload_tracking(rx.upload_files("upload_tracking")),
            # 스타일 설정
            border="1px dashed #60a5fa",
            border_radius="0.75rem",
            padding="1.5rem",
            cursor="pointer",
            background_color="white",
            width="100%",
            transition="all 0.2s",
            _hover={"background_color": "#eff6ff", "border_color": "#2563eb"},
        ),
        # 로딩 인디케이터
        rx.cond(
            State.is_loading,
            rx.hstack(
                rx.spinner(size="2", color="blue"),
                rx.text("데이터 처리 중...", font_size="0.875rem", color="gray"),
                spacing="2",
                align_items="center",
                margin_top="2",
            ),
        ),
        width="100%",
        align_items="center",
    )


# ==========================================
# 0. 데이터 모델 정의
# ==========================================


# 1. 총괄 피킹 UI용 (그룹화)
class TotalOption(BaseModel):
    """그룹 내 옵션 정보"""

    no: int
    productOrderId: str
    productName: str
    productOption: str
    total_quantity: int


class TotalGroup(BaseModel):
    """상품명으로 묶인 그룹"""

    productName: str
    options: List[TotalOption]


# 2. 엑셀 다운로드용 (Flat)
class TotalItem(BaseModel):
    no: int
    productOrderId: str
    productName: str
    productOption: str
    total_quantity: int


# 3. 개별 주문 UI 및 로직용
class OrderItemFlat(BaseModel):
    """평탄화된 주문 아이템"""

    orderId: str
    productOrderId: str  # [추가] 네이버 상품 주문 번호 (발송 처리용)
    productName: str
    productOption: str
    quantity: int


# [신규] 개별 주문 내부의 옵션 (담기 버튼용 키 포함)
class OrderOption(BaseModel):
    # productOptionId: str
    productOption: str
    quantity: int
    unique_key: str  # 체크박스 토글용 ID (주문번호_상품_옵션)


# [신규] 개별 주문 내부의 상품 그룹
class OrderProductGroup(BaseModel):
    productName: str
    options: List[OrderOption]


# [수정] 주문 모델 (groups 필드 추가)
class OrderModel(BaseModel):
    """주문 건 데이터 모델"""

    orderId: str
    orderDate: str
    receiver_name: str
    receiver_tel: str
    address: str
    # [핵심] 여기에 그룹화된 상품 리스트가 들어갑니다.
    groups: List[OrderProductGroup]


# ==========================================
# 2. Reflex State
# ==========================================
class State(rx.State):
    target_from_date: str = datetime.datetime.now().strftime("%Y-%m-%d")
    target_to_date: str = datetime.datetime.now().strftime("%Y-%m-%d")
    is_loading: bool = False
    error_msg: str = ""
    _all_data_raw: list[dict] = []

    view_mode: str = "MULTI"
    batch_size: str = "5"
    current_batch_page: int = 1
    total_batch_pages: int = 1

    count_single: int = 0
    count_multi: int = 0

    # 데이터 리스트
    total_list: list[TotalItem] = []  # 엑셀용
    total_list_grouped: List[TotalGroup] = []  # UI용
    order_list: list[OrderModel] = []
    order_items_flat: list[OrderItemFlat] = []

    # 체크 상태 관리
    checked_total_items: list[str] = []
    checked_order_items: list[str] = []

    tracking_numbers: Dict[str, str] = {}
    tracking_statuses: Dict[str, str] = {}

    upload_status_options: List[List[Any]] = []
    dispatch_progress_msg: str = ""

    def toggle_status_filter(self, status_name: str):
        """버튼 클릭 시 해당 상태의 선택 여부를 반전(Toggle)"""
        new_options = []
        for item in self.upload_status_options:
            if item[0] == status_name:
                # [핵심] 현재 값(item[1])의 반대(!)로 저장
                new_options.append([item[0], not item[1]])
            else:
                new_options.append(item)

        self.upload_status_options = new_options

    @rx.event
    def select_dispatch_status(self, value, key):
        self.upload_status_options[key] = value

    def set_target_from_date(self, date):
        self.target_from_date = date

    def set_target_to_date(self, date):
        self.target_to_date = date

    async def handle_upload_tracking(self, files: list[rx.UploadFile]):
        """엑셀 파일 업로드 후 송장번호 매핑"""
        self.is_loading = True
        yield

        try:
            if not self._all_data_raw:
                self.error_msg = "먼저 '조회' 버튼을 눌러 주문 데이터를 불러와주세요."
                self.is_loading = False
                return
            file = files[0]
            upload_data = await file.read()

            # Polars로 엑셀 읽기
            # [중요] 엑셀 컬럼명은 '주문번호', '송장번호' 라고 가정합니다.
            df_excel = pl.read_excel(
                BytesIO(upload_data),
                engine="calamine",
                columns=["받는분", "운송장번호", "주소_1", "전화번호_1", "예약상태"],
            )

            name_col = "받는분"
            addr_col = "주소_1"
            track_col = "운송장번호"
            phone_col = "phone_num"
            status_col = "예약상태"
            if not (name_col and addr_col and track_col):
                self.error_msg = f"필수 컬럼을 찾을 수 없습니다. (현재 감지됨: {name_col}, {addr_col}, {track_col})"
                self.is_loading = False
                return

            df_excel = (
                df_excel.with_columns(
                    pl.col("전화번호_1")
                    .str.split("-")
                    .list.slice(0, 2)
                    .list.join("")
                    .alias("phone_num")
                )
                .with_columns(
                    pl.concat_str([name_col, phone_col, addr_col])
                    .str.replace_all(" ", "")
                    .cast(pl.String)
                    .alias("match_key")
                )
                .filter(pl.col(track_col).is_not_null())
            )
            df_api = pl.from_dicts(self._all_data_raw)
            df_api = df_api.with_columns(
                pl.col("receiver_tel")
                .str.split("-")
                .list.slice(0, 2)
                .list.join("")
                .alias("phone_num"),
                pl.col("addr_base")
                .str.split(" ")
                .list.slice(0, 3)
                .list.join("")
                .alias("addr_new"),
            ).with_columns(
                pl.concat_str(["receiver_name", "phone_num", "addr_new"])
                .str.replace_all(" ", "")
                .alias("match_key")
            )
            # print(df_excel.select("match_key", name_col, addr_col, phone_col))
            # print(
            #     df_api.select(
            #         pl.col(["match_key", "receiver_name", "phone_num", "addr_new"])
            #     )
            # )

            joined_df = df_api.join(df_excel, on="match_key", how="inner")
            if joined_df.is_empty():
                yield rx.toast.error(
                    "일치하는 주문을 찾을 수 없습니다.\n(이름/주소가 정확히 일치해야 합니다)",
                    position="top-center",
                )
                # self.error_msg =
                self.is_loading = False
                return

            tn_map = dict(
                zip(
                    joined_df["orderId"].to_list(),
                    joined_df[track_col].cast(pl.String).to_list(),
                )
            )
            self.tracking_numbers.update(tn_map)
            if status_col:
                st_map = dict(
                    zip(
                        joined_df["orderId"].to_list(),
                        joined_df[status_col].cast(pl.String).to_list(),
                    )
                )
                self.tracking_statuses.update(st_map)
                unique_stats = sorted(list(set(st_map.values())))
                self.upload_status_options = [[s, True] for s in unique_stats]
            else:
                self.upload_status_options = []
            yield rx.toast.info(
                f"총 {len(tn_map)}건 매핑 완료! 발송 대상 예약상태를 선택해주세요.",
                position="top-center",
            )
        except Exception as e:
            self.error_msg = f"매핑 중 에러 발생: {str(e)}"
            print(f"Error details: {e}")
        finally:
            self.is_loading = False

    # [수정] 단일 주문 발송 (배치 처리 + 담은 상품만 + Async 적용)
    async def process_single_dispatch(self, order_id: str):
        # 1. 송장번호 확인
        tn = self.tracking_numbers.get(order_id, "")
        if not tn:
            self.error_msg = "송장번호를 확인할 수 없습니다. 송장 번호를 확인해주세요."

        # 2. 발송 대상 아이템 수집 (현재 주문 & '담기' 체크된 상품만)
        target_items = []
        for item in self.order_items_flat:
            if item.orderId == order_id:
                # 키 생성 (체크 여부 확인용)
                item_key = f"{item.orderId}_{item.productName}_{item.productOption}"
                if item_key in self.checked_order_items:
                    target_items.append(item)

        if not target_items:
            yield rx.toast.error(
                "선택된(담기) 상품이 없습니다.\n발송할 상품의 '담기' 버튼을 눌러주세요.",
                position="top-center",
            )
            # yield rx.window_alert(
            #     "선택된(담기) 상품이 없습니다.\n발송할 상품의 '담기' 버튼을 눌러주세요."
            # )

        # 3. 토큰 및 시간 설정
        token = get_token(CLIENT_ID, CLIENT_SECRET)
        if not token:
            yield rx.toast.error("토큰 발급 실패", position="top-center")

        exact_time = (
            datetime.datetime.now()
            .replace(tzinfo=datetime.timezone(datetime.timedelta(hours=9)))
            .isoformat(timespec="milliseconds")
        )

        # 4. API 데이터 포맷 변환
        all_dispatch_data = []
        for item in target_items:
            all_dispatch_data.append(
                {
                    "productOrderId": item.productOrderId,
                    "deliveryMethod": "DELIVERY",
                    "deliveryCompanyCode": "CJGLS",
                    "trackingNumber": tn,
                    "dispatchDate": exact_time,
                }
            )

        total_count = len(all_dispatch_data)

        # 5. 배치 처리 루프 시작
        self.is_loading = True
        self.dispatch_progress_msg = f"주문 {order_id} 발송 시작 ({total_count}건)..."
        yield  # UI 갱신

        batch_size = 30
        success_total = 0
        fail_total = 0

        for i in range(0, total_count, batch_size):
            # (1) 배치 슬라이싱
            batch = all_dispatch_data[i : i + batch_size]

            # (2) UI 업데이트
            current_end = min(i + batch_size, total_count)
            self.dispatch_progress_msg = (
                f"🚀 개별 발송 중... ({i + 1} ~ {current_end} / {total_count})"
            )
            yield

            try:
                # (3) API 호출 (비동기)
                result = await asyncio.to_thread(dispatch_batch_api, token, batch)

                if "data" in result:
                    success_cnt = len(result["data"].get("successProductOrderIds", []))
                    success_total += success_cnt
                    fail_total += len(batch) - success_cnt
                else:
                    fail_total += len(batch)
                    print(f"Batch Error: {result}")

            except Exception as e:
                print(f"Error: {e}")
                fail_total += len(batch)

        # 6. 최종 마무리
        self.is_loading = False
        self.dispatch_progress_msg = ""  # 메시지 초기화

        if fail_total == 0:
            yield rx.toast.success(
                f"✅ {success_total}건 발송 성공", duration=3000, position="top-center"
            )
            yield State.fetch_orders
        else:
            yield rx.toast.error(
                f"❌ {fail_total}건 실패", duration=3000, position="top-center"
            )
            if success_total > 0:
                yield State.fetch_orders

    async def process_bulk_dispatch(self):
        target_orders = [
            o for o in self.order_list if self.tracking_numbers.get(o.orderId)
        ]
        if not target_orders:
            yield rx.toast.error(
                "송장번호가 입력된 주문이 없습니다.", position="top-center"
            )
            return
        if self.upload_status_options:
            active_statuses = [
                item[0] for item in self.upload_status_options if item[1]
            ]
            if not self.selected_statuses:
                yield rx.toast.error(
                    "발송할 예약상태를 최소 하나 이상 선택해주세요!",
                    position="top-center",
                )
                return
            filtered_orders = []
            for order in target_orders:
                st = self.tracking_statuses.get(order.orderId)
                if st in active_statuses:
                    filtered_orders.append(order)

            target_orders = filtered_orders

        if not target_orders:
            yield rx.toast.error(
                "선택한 상태에 해당하는 발송 대상이 없습니다!", position="top-center"
            )
            return
        token = get_token(CLIENT_ID, CLIENT_SECRET)
        if not token:
            yield rx.toast.error("토큰 발급 실패")
            return

        dispatch_date = (
            datetime.now()
            .replace(tzinfo=datetime.timezone(datetime.timedelta(hours=9)))
            .isoformat(timespec="milliseconds")
        )
        all_dispatch_data = []
        for order in target_orders:
            tn = self.tracking_numbers.get(order.orderId)
            items = [i for i in self.order_items_flat if i.orderId == order.orderId]

            for item in items:
                item_key = f"{item.orderId}_{item.productName}_{item.productOption}"
                if item_key in self.checked_order_items:
                    all_dispatch_data.append(
                        {
                            "productOrderId": item.productOrderId,
                            "deliveryMethod": "DELIVERY",
                            "deliveryCompanyCode": "CJGLS",
                            "trackingNumber": tn,
                            "dispatchDate": dispatch_date,
                        }
                    )
        total_count = len(all_dispatch_data)
        if total_count == 0:
            yield rx.toast.error(
                "송장번호는 매칭되었지만, '담기' 처리된 상품이 없습니다.",
                position="top-center",
            )
            return
        self.is_loading = True
        yield rx.toast.info(
            f"총 {total_count}건 발송을 시작합니다...", position="top-center"
        )

        batch_size = 30
        success_total = 0
        fail_total = 0

        for i in range(0, total_count, batch_size):
            batch = all_dispatch_data[i : i + batch_size]

            current_end = min(i + batch_size, total_count)
            self.dispatch_progress_msg = (
                f"🚀 발송 중... ({i + 1} ~ {current_end} / {total_count}건)"
            )
            yield

            try:
                # (3) API 호출 (비동기 스레드로 실행하여 UI 멈춤 방지)
                # 참고 코드의 fetch_items 역할 -> dispatch_batch_api
                result = await asyncio.to_thread(dispatch_batch_api, token, batch)

                # (4) 결과 집계
                if "data" in result:
                    success_cnt = len(result["data"].get("successProductOrderIds", []))
                    # fail_infos = result["data"].get("failProductOrderInfos", []) # 필요시 사용
                    success_total += success_cnt
                    fail_total += len(batch) - success_cnt
                else:
                    fail_total += len(batch)
                    print(f"Batch Error: {result}")

            except Exception as e:
                print(f"Loop Error: {e}")
                fail_total += len(batch)

            await asyncio.sleep(0.5)

        self.is_loading = False
        self.dispatch_progress_msg = ""

        if fail_total == 0:
            yield rx.toast.success(
                f"✅ {success_total}건 모두 발송 완료!",
                duration=3000,
                position="top-center",
            )
            yield State.fetch_orders
        else:
            yield rx.toast.error(
                f"⚠️ 완료: {success_total}건 / 실패: {fail_total}건",
                duration=5000,
                position="top-center",
            )
            if success_total > 0:
                yield State.fetch_orders

    def _handle_dispatch_result(self, result):
        if "data" in result:
            success_ids = result["data"].get("successProductOrderIds", [])
            fail_infos = result["data"].get("failProductOrderInfos", [])

            msg = []
            if success_ids:
                msg.append(f"✅ {len(success_ids)}건 발송 성공")
            if fail_infos:
                msg.append(
                    f"❌ {len(fail_infos)}건 실패 ({fail_infos[0].get('message')})"
                )

            rx.toast.error("\n".join(msg), position="top-center")
            # 성공 시 목록 갱신
            if success_ids:
                return State.fetch_orders
        else:
            rx.toast.error(f"API 오류: {result}", position="top-center")

    # --- 체크박스(버튼) 토글 로직 ---
    def toggle_total_item(self, item_key: str):
        if item_key in self.checked_total_items:
            self.checked_total_items = [
                k for k in self.checked_total_items if k != item_key
            ]
        else:
            self.checked_total_items = self.checked_total_items + [item_key]

    def toggle_order_item(self, item_key: str):
        if item_key in self.checked_order_items:
            self.checked_order_items = [
                k for k in self.checked_order_items if k != item_key
            ]
        else:
            self.checked_order_items = self.checked_order_items + [item_key]

    def toggle_all_in_order(self, order_id: str):
        # 1. 해당 주문에 속한 모든 아이템 키 생성
        target_keys = {
            f"{i.orderId}_{i.productName}_{i.productOption}"
            for i in self.order_items_flat
            if i.orderId == order_id
        }

        if not target_keys:
            return

        current_checked_set = set(self.checked_order_items)

        # 2. 이미 모두 체크되어 있는지 확인 (부분집합 여부)
        is_all_checked = target_keys.issubset(current_checked_set)

        if is_all_checked:
            # 이미 다 담겨있으면 -> 전체 취소 (빼기)
            self.checked_order_items = list(current_checked_set - target_keys)
        else:
            # 하나라도 안 담겨있으면 -> 전체 담기 (합치기)
            self.checked_order_items = list(current_checked_set | target_keys)

    def fetch_orders(self):
        self.is_loading = True
        self.error_msg = ""
        self._all_data_raw = []
        self.total_list = []
        self.total_list_grouped = []
        self.order_list = []
        self.order_items_flat = []
        self.checked_total_items = []
        self.checked_order_items = []
        self.tracking_numbers = {}
        yield

        try:
            token = get_token(CLIENT_ID, CLIENT_SECRET)
            if not token:
                self.error_msg = "토큰 발급 실패"
                self.is_loading = False
                return

            product_order_ids = get_order_list(
                token, self.target_from_date, self.target_to_date, "PAYED"
            )
            if not product_order_ids:
                self.error_msg = f"{self.target_from_date}부터 {self.target_to_date}까지 조회된 미발송 주문이 없습니다."
                self.is_loading = False
                return

            raw_data_list = get_order_detail(token, product_order_ids)
            if not raw_data_list:
                self.error_msg = "주문 정보를 불러오지 못했습니다."
                self.is_loading = False
                return

            # Polars 가공
            df = pl.from_dicts(raw_data_list)
            df = df.unnest("order").unnest("productOrder")
            df = df.with_columns(
                pl.col("shippingAddress").struct.field("name").alias("receiver_name"),
                pl.col("shippingAddress").struct.field("tel1").alias("receiver_tel"),
                pl.col("shippingAddress")
                .struct.field("baseAddress")
                .alias("addr_base"),
                pl.col("shippingAddress")
                .struct.field("detailedAddress")
                .alias("addr_detail"),
                pl.col("quantity").cast(pl.Int32),
                pl.col("productOption").fill_null("-"),
            )
            df = df.with_columns(pl.len().over("orderId").alias("count"))

            self._all_data_raw = df.to_dicts()

            unique_orders = df.unique(subset=["orderId"])
            self.count_single = unique_orders.filter(pl.col("count") == 1).height
            self.count_multi = unique_orders.filter(pl.col("count") > 1).height

            self.view_mode = "MULTI"
            self.current_batch_page = 1
            self.update_view()

        except Exception as e:
            self.error_msg = f"에러: {str(e)}"
            print(f"Error: {e}")
        finally:
            self.is_loading = False

    def update_view(self):
        if not self._all_data_raw:
            return

        df = pl.from_dicts(self._all_data_raw)
        # 1. 필터링
        if self.view_mode == "SINGLE":
            df_target = df.filter(pl.col("count") == 1)
        else:
            df_target = df.filter(pl.col("count") > 1)

        # 2. 배치 처리
        unique_order_ids = (
            df_target.select("orderId").unique().sort("orderId")["orderId"].to_list()
        )
        b_size = int(self.batch_size)
        total_orders = len(unique_order_ids)
        self.total_batch_pages = (
            math.ceil(total_orders / b_size) if total_orders > 0 else 1
        )

        start_idx = (self.current_batch_page - 1) * b_size
        end_idx = start_idx + b_size
        current_batch_ids = unique_order_ids[start_idx:end_idx]
        df_batch = df_target.filter(pl.col("orderId").is_in(current_batch_ids))

        if df_batch.is_empty():
            self.total_list = []
            self.total_list_grouped = []
            self.order_list = []
            self.order_items_flat = []
            return

        # ------------------------------------------------
        # (1) 총괄 리스트 처리
        # ------------------------------------------------
        df_total = (
            df_batch.group_by(["productOrderId", "productName", "productOption"])
            .agg(pl.col("quantity").sum().alias("total_quantity"))
            .sort(["productName", "productOption"])
        )

        # 1-1. Flat List (엑셀용)
        self.total_list = [
            TotalItem(
                no=idx + 1,
                productOrderId=row["productOrderId"],
                productName=row["productName"],
                productOption=row["productOption"],
                total_quantity=row["total_quantity"],
            )
            for idx, row in enumerate(df_total.to_dicts())
        ]

        # 1-2. Grouped List (UI용)
        grouped_dict = {}
        for item in self.total_list:
            p_name = item.productName
            if p_name not in grouped_dict:
                grouped_dict[p_name] = []

            # 옵션 객체 생성
            opt_obj = TotalOption(
                no=item.no,
                productOrderId=item.productOrderId,
                productName=item.productName,
                productOption=item.productOption,
                total_quantity=item.total_quantity,
            )
            grouped_dict[p_name].append(opt_obj)

        # TotalGroup 객체 리스트로 변환
        self.total_list_grouped = [
            TotalGroup(productName=k, options=v) for k, v in grouped_dict.items()
        ]

        # ------------------------------------------------
        # (2) 개별 주문 리스트 처리
        # ------------------------------------------------
        unique_orders_batch = df_batch.unique(subset=["orderId"]).sort("orderDate")

        temp_order_list = []
        temp_items_flat = []  # 엑셀용은 그대로 유지

        for row in unique_orders_batch.iter_rows(named=True):
            oid = row["orderId"]

            # 1. 현재 주문에 해당하는 아이템만 추출
            items_df = df_batch.filter(pl.col("orderId") == oid)

            # 2. 상품명(productName) 기준으로 그룹화
            current_order_groups = []

            # 이 주문에 포함된 유니크한 상품명 추출
            unique_products = (
                items_df.select("productName").unique().to_series().to_list()
            )

            for p_name in unique_products:
                # 해당 상품의 옵션들만 추출
                options_df = items_df.filter(pl.col("productName") == p_name).sort(
                    "productOption"
                )

                options_list = []
                for opt in options_df.iter_rows(named=True):
                    # 고유 키 생성
                    u_key = f"{oid}_{p_name}_{opt['productOption']}"

                    # 옵션 객체 생성
                    options_list.append(
                        OrderOption(
                            # productOptionId=opt["productOptionId"],
                            productOption=opt["productOption"],
                            quantity=opt["quantity"],
                            unique_key=u_key,
                        )
                    )

                    # (엑셀용 Flat 데이터도 같이 수집)
                    temp_items_flat.append(
                        OrderItemFlat(
                            orderId=oid,
                            productOrderId=opt["productOrderId"],
                            productName=p_name,
                            productOption=opt["productOption"],
                            quantity=opt["quantity"],
                        )
                    )

                # 상품 그룹 객체 생성 후 리스트에 추가
                current_order_groups.append(
                    OrderProductGroup(productName=p_name, options=options_list)
                )

            # 3. 주문 객체 생성 (groups 포함)
            temp_order_list.append(
                OrderModel(
                    orderId=oid,
                    orderDate=row["orderDate"][:10],
                    receiver_name=row["receiver_name"],
                    receiver_tel=row["receiver_tel"],
                    address=f"{row['addr_base']} {row['addr_detail']}",
                    groups=current_order_groups,  # [핵심] 그룹화된 데이터 주입
                )
            )

        self.order_list = temp_order_list
        self.order_items_flat = temp_items_flat

    # --- 페이지/모드 설정 ---
    def set_view_mode(self, mode: str):
        self.view_mode = mode
        self.current_batch_page = 1
        self.update_view()

    def set_batch_size(self, size: str):
        self.batch_size = size
        self.current_batch_page = 1
        self.update_view()

    def set_prev_page(self):
        if self.current_batch_page > 1:
            self.current_batch_page -= 1
            self.update_view()

    def set_next_page(self):
        if self.current_batch_page < self.total_batch_pages:
            self.current_batch_page += 1
            self.update_view()

    # --- 엑셀 다운로드 ---
    def download_total_excel(self):
        if not self.total_list:
            return
        data = [
            {
                "No.": i.no,
                "상품주문ID": i.productOrderId,
                "상품명": i.productName,
                "옵션": i.productOption,
                "수량": i.total_quantity,
            }
            for i in self.total_list
        ]
        return self._generate_excel(
            data, f"총괄_{self.view_mode}_p{self.current_batch_page}.xlsx"
        )

    def download_individual_excel(self):
        if not self.order_list:
            return
        data = []
        for order in self.order_list:
            items = [i for i in self.order_items_flat if i.orderId == order.orderId]
            for idx, item in enumerate(items):
                data.append(
                    {
                        "주문번호": order.orderId if idx == 0 else "",
                        "받는분": order.receiver_name if idx == 0 else "",
                        "상품주문ID": order.productOrderId if idx == 0 else "",
                        "상품명": item.productName,
                        "옵션": item.productOption,
                        "수량": item.quantity,
                    }
                )
        return self._generate_excel(
            data, f"개별_{self.view_mode}_p{self.current_batch_page}.xlsx"
        )

    def _generate_excel(self, data, filename):
        df = pl.DataFrame(data)
        buffer = BytesIO()
        df.write_excel(buffer)
        buffer.seek(0)
        return rx.download(data=buffer.getvalue(), filename=filename)


# ==========================================
# 3. UI Components (모바일 리스트 뷰)
# ==========================================


# --- [1] 총괄 피킹 뷰 컴포넌트 ---
# [수정] 옵션 한 줄 렌더링 (상품명 제외하고 옵션만 깔끔하게)
def render_total_option_row(item: TotalOption):
    """그룹 내부의 옵션 행 렌더링"""
    item_key = f"{item.productName}_{item.productOption}"
    is_checked = State.checked_total_items.contains(item_key)

    return rx.hstack(
        # 1. 왼쪽: 옵션명
        rx.text(
            item.productOption,
            font_size="0.9em",
            color=rx.cond(is_checked, "#bbb", "#333"),
            text_decoration=rx.cond(is_checked, "line-through", "none"),
            width="100%",  # 공간 차지
        ),
        rx.spacer(),
        # 2. 중간: 수량
        rx.text(
            f"{item.total_quantity}개",
            font_weight="bold",
            font_size="1em",
            color=rx.cond(is_checked, "#bbb", "blue"),
            min_width="40px",
            text_align="right",
            margin_right="10px",
        ),
        # 3. 오른쪽: 담기 버튼
        rx.button(
            rx.cond(is_checked, "취소", "담기"),
            on_click=lambda: State.toggle_total_item(item_key),
            size="1",
            variant=rx.cond(is_checked, "outline", "solid"),
            color_scheme=rx.cond(is_checked, "gray", "blue"),
            width="50px",
            padding_x="0",
        ),
        width="100%",
        padding_y="10px",  # 위아래 간격 넉넉하게
        padding_x="10px",  # 좌우 안쪽 여백
        border_bottom="1px solid #f0f0f0",  # 연한 구분선
        align_items="center",
        background_color=rx.cond(
            is_checked, "#fafafa", "white"
        ),  # 체크되면 배경색 살짝 변경
    )


# [수정] 상품 그룹 카드 (헤더 + 리스트)
def render_total_product_group(group: TotalGroup):
    """상품명 헤더 하나에 옵션 리스트들이 달리는 카드 형태"""
    return rx.box(
        rx.vstack(
            # [헤더] 상품명 (상단 고정)
            rx.box(
                rx.text(
                    group.productName,
                    font_weight="bold",
                    font_size="1.05em",
                    color="white",
                ),
                background_color="#4A5568",  # 진한 회색 헤더
                padding="12px",
                width="100%",
                border_top_left_radius="8px",
                border_top_right_radius="8px",
            ),
            # [바디] 옵션 리스트들 (반복문)
            rx.vstack(
                rx.foreach(group.options, render_total_option_row),
                width="100%",
                spacing="0",  # 리스트 간격 없애고 border로 구분
            ),
            width="100%",
            spacing="0",
        ),
        # 카드 스타일
        width="100%",
        margin_bottom="20px",
        border="1px solid #e2e8f0",
        border_radius="8px",
        box_shadow="0 2px 4px rgba(0,0,0,0.08)",  # 그림자 살짝
        background_color="white",
    )


def total_picking_view():
    return rx.vstack(
        rx.flex(
            rx.heading(f"📦 총괄 ({State.view_mode})", size="5"),
            rx.spacer(),
            rx.button(
                "📥 엑셀로 다운받기",
                on_click=State.download_total_excel,
                color_scheme="green",
                size="2",
            ),
            width="100%",
            align="center",
            margin_bottom="10px",
        ),
        rx.cond(
            State.total_list_grouped,
            rx.vstack(
                rx.foreach(State.total_list_grouped, render_total_product_group),
                width="100%",
            ),
            rx.text("데이터가 없습니다.", color="gray"),
        ),
        width="100%",
        padding="10px",
    )


# --- [2] 개별 포장 뷰 컴포넌트 ---
# [수정] 개별 포장용 옵션 한 줄 (상품명 없이 옵션만)
def render_order_option_row(item: OrderOption):
    is_checked = State.checked_order_items.contains(item.unique_key)

    return rx.hstack(
        # 옵션명
        rx.text(
            f"└ {item.productOption}",
            font_size="0.9em",
            color=rx.cond(is_checked, "#bbb", "#555"),
            text_decoration=rx.cond(is_checked, "line-through", "none"),
            width="100%",
        ),
        rx.spacer(),
        # 수량
        rx.text(
            f"{item.quantity}",
            font_weight="bold",
            font_size="1.0em",
            color=rx.cond(is_checked, "#bbb", "red"),
            min_width="30px",
            text_align="right",
            margin_right="10px",
        ),
        # 담기 버튼
        rx.button(
            rx.cond(is_checked, "취소", "담기"),
            on_click=lambda: State.toggle_order_item(item.unique_key),
            size="1",
            variant=rx.cond(is_checked, "outline", "solid"),
            color_scheme=rx.cond(is_checked, "gray", "blue"),
            width="50px",
            padding_x="0",
        ),
        width="100%",
        padding_y="8px",
        border_bottom="1px dashed #eee",
        align_items="center",
    )


# [신규] 개별 포장용 상품 그룹 (헤더 + 옵션들)
def render_order_product_group(group: OrderProductGroup):
    return rx.box(
        rx.vstack(
            # 상품명 헤더 (총괄과 구분되게 약간 연한색이나 다른 스타일 적용 가능, 여기선 통일)
            rx.text(
                group.productName,
                font_weight="bold",
                font_size="1em",
                color="#2d3748",
                background_color="#edf2f7",  # 총괄보다는 살짝 연한 회색 배경
                padding="8px",
                width="100%",
                border_radius="5px",
            ),
            # 옵션 리스트
            rx.vstack(
                rx.foreach(group.options, render_order_option_row),
                width="100%",
                padding_x="5px",
                spacing="0",
            ),
            width="100%",
            spacing="1",
        ),
        width="100%",
        margin_bottom="10px",
    )


# [수정] 주문 카드 (그룹 리스트 반복)
def render_order_card(order: OrderModel):
    return rx.box(
        rx.vstack(
            # 1. 주문자 정보 헤더
            rx.flex(
                rx.vstack(
                    rx.text(order.receiver_name, font_weight="bold", font_size="1.2em"),
                    rx.text(order.receiver_tel, font_size="0.9em", color="#666"),
                    align_items="start",
                    spacing="1",
                ),
                rx.spacer(),
                rx.button(
                    "전체 담기",
                    on_click=lambda: State.toggle_all_in_order(order.orderId),
                    size="4",
                    variant="soft",
                    color_scheme="blue",
                    border_radius="full",
                    padding_x="12px",
                    margin_x="10px",
                ),
                rx.spacer(),
                rx.vstack(
                    rx.text(order.orderDate, font_size="0.8em", color="#666"),
                    rx.text(order.orderId, font_size="0.7em", color="#999"),
                    align_items="end",
                    spacing="1",
                ),
                width="100%",
                padding_bottom="10px",
                border_bottom="2px solid #333",
                margin_bottom="10px",
            ),
            # 2. 주소
            rx.text(
                f"📍 {order.address}",
                font_size="0.95em",
                color="#333",
                margin_bottom="15px",
                font_weight="500",
            ),
            # 3. 상품 그룹 리스트 렌더링
            rx.vstack(
                rx.foreach(
                    order.groups,  # [핵심] 그룹핑된 데이터를 순회
                    render_order_product_group,
                ),
                width="100%",
            ),
            width="100%",
        ),
        rx.button(
            "📦 개별 발송",
            on_click=lambda: State.process_single_dispatch(order.orderId),
            color_scheme="amber",
            size="4",
            width="100%",
            # [추가] 로딩 중이면 클릭 방지
            disabled=State.is_loading,
        ),
        class_name="print-card",
        padding="15px",
        margin_bottom="20px",
        border="1px solid #ccc",
        border_radius="10px",
        background_color="white",
        box_shadow="0 2px 5px rgba(0,0,0,0.05)",
    )


def individual_packing_view():
    return rx.vstack(
        rx.flex(
            rx.heading(f"📝 개별 포장", size="5"),
            rx.spacer(),
            rx.button(
                "📥 엑셀",
                on_click=State.download_individual_excel,
                color_scheme="green",
                size="2",
            ),
            width="100%",
            align="center",
            margin_bottom="10px",
        ),
        rx.cond(
            State.order_list,
            rx.vstack(rx.foreach(State.order_list, render_order_card), width="100%"),
            rx.text("데이터가 없습니다.", color="gray"),
        ),
        width="100%",
        padding="10px",
    )


# --- Common Components ---
def search_bar():
    return rx.box(
        rx.vstack(
            rx.text(
                "🗓️ 일자 설정",
                font_weight="bold",
                font_size="1.1em",
            ),
            rx.flex(
                rx.vstack(
                    rx.hstack(
                        rx.text("시작일:", font_weight="bold", margin_right="2px"),
                        rx.input(
                            type="date",
                            value=State.target_from_date,
                            on_change=State.set_target_from_date,
                            width="160px",
                        ),
                    ),
                    rx.hstack(
                        rx.text("종료일:", font_weight="bold", margin_right="2px"),
                        rx.input(
                            type="date",
                            value=State.target_to_date,
                            on_change=State.set_target_to_date,
                            width="160px",
                        ),
                    ),
                    spacing="1",
                ),
                rx.button(
                    "조회",
                    on_click=State.fetch_orders,
                    color_scheme="tomato",
                    size="4",
                    margin_left="20px",
                    variant="surface",
                ),
                spacing="4",
                align="center",
                justify="center",
            ),
        ),
        justify="center",
        align="center",
        padding="15px",
        width="100%",
        border_bottom="1px solid #eee",
        class_name="no-print",
    )


def control_panel():
    return rx.box(
        rx.vstack(
            rx.text(
                "🛠️ 작업 설정",
                font_weight="bold",
                font_size="1.1em",
                color_scheme="indigo",
            ),
            # 1. [교체됨] 새로운 드래그 앤 드롭 업로드 UI + 일괄 발송 버튼
            rx.vstack(
                rx.upload(
                    rx.button(
                        "📂 송장 엑셀 업로드",
                        color_scheme="teal",
                        variant="solid",
                        size="3",
                        width="100%",  # 버튼이 꽉 차게
                        cursor="pointer",
                    ),
                    id="upload_tracking",
                    accept={".xlsx": [".xlsx"], ".xls": [".xls"]},
                    max_files=1,
                    multiple=False,
                    # 파일 선택 즉시 업로드 핸들러 실행
                    on_drop=State.handle_upload_tracking(
                        rx.upload_files("upload_tracking")
                    ),
                    border="none",
                    padding="0",
                    width="100%",  # 업로드 영역 너비
                ),
                rx.button(
                    "🚀 선택 상태 주문 일괄 발송",
                    on_click=State.process_bulk_dispatch,
                    color_scheme="tomato",
                    size="3",
                    width="100%",  # 버튼 꽉 차게
                    margin_top="5px",
                ),
                width="100%",
                spacing="3",
                margin_bottom="15px",
            ),
            rx.cond(
                State.upload_status_options.length() > 0,
                rx.box(
                    rx.text(
                        "발송 대상 선택 (터치하여 선택/해제):",
                        font_size="0.9em",
                        font_weight="bold",
                        margin_bottom="8px",
                    ),
                    # 버튼들을 가로로 배치 (줄바꿈 허용)
                    rx.flex(
                        rx.foreach(
                            State.upload_status_options,
                            lambda status: rx.button(
                                # 버튼 텍스트: 상태명
                                status[0],
                                # [핵심] 클릭 시 토글 함수 호출
                                on_click=lambda: State.toggle_status_filter(status[0]),
                                # [디자인 로직] 선택됨(True) -> solid(채움) / 선택안됨(False) -> outline(테두리)
                                variant=rx.cond(status[1], "solid", "outline"),
                                # [색상 로직] 선택됨 -> blue / 선택안됨 -> gray
                                color_scheme=rx.cond(status[1], "blue", "gray"),
                                # 모바일 터치하기 좋게 둥글고 적당한 크기
                                border_radius="full",
                                size="2",
                                cursor="pointer",
                                margin_bottom="5px",  # 줄바꿈 시 간격
                            ),
                        ),
                        justify="center",
                        flex_wrap="wrap",  # 공간 부족하면 다음 줄로
                        gap="8px",  # 버튼 사이 간격
                    ),
                    padding="12px",
                    background_color="#f8fafc",
                    border="1px solid #e2e8f0",
                    border_radius="12px",
                    width="100%",
                    margin_bottom="10px",
                ),
            ),
            rx.cond(
                State.dispatch_progress_msg != "",
                rx.box(
                    rx.spinner(size="2", color="purple", margin_right="10px"),
                    rx.text(
                        State.dispatch_progress_msg, font_weight="bold", color="purple"
                    ),
                    display="flex",
                    align_items="center",
                    justify_content="center",
                    padding="10px",
                    background_color="#f3e8ff",
                    border_radius="8px",
                    width="100%",
                    margin_top="5px",
                ),
            ),
            rx.cond(
                State.is_loading,
                rx.text(
                    "🔄 데이터 처리 중...",
                    color="blue",
                    font_size="0.9em",
                    text_align="center",
                    width="100%",
                ),
            ),
            rx.divider(margin_bottom="15px"),
            rx.flex(
                rx.flex(
                    rx.button(
                        f"S ({State.count_single})",
                        color_scheme=rx.cond(
                            State.view_mode == "SINGLE", "blue", "gray"
                        ),
                        on_click=lambda: State.set_view_mode("SINGLE"),
                        size="2",
                    ),
                    rx.button(
                        f"M ({State.count_multi})",
                        color_scheme=rx.cond(
                            State.view_mode == "MULTI", "orange", "gray"
                        ),
                        on_click=lambda: State.set_view_mode("MULTI"),
                        size="2",
                    ),
                    gap="5px",
                ),
                rx.spacer(),
                rx.flex(
                    rx.select(
                        ["5", "10", "15"],
                        value=State.batch_size,
                        on_change=State.set_batch_size,
                        width="60px",
                    ),
                    rx.text("건"),
                    align="center",
                    gap="5px",
                    margin_x="10px",
                ),
                rx.spacer(),
                rx.flex(
                    rx.button(
                        "<",
                        on_click=State.set_prev_page,
                        disabled=State.current_batch_page <= 1,
                        size="2",
                    ),
                    rx.text(
                        f"{State.current_batch_page}/{State.total_batch_pages}",
                        font_weight="bold",
                        width="40px",
                        text_align="center",
                    ),
                    rx.button(
                        ">",
                        on_click=State.set_next_page,
                        disabled=State.current_batch_page >= State.total_batch_pages,
                        size="2",
                    ),
                    align="center",
                    gap="5px",
                ),
                width="100%",
                flex_wrap="wrap",
                align="center",
            ),
            padding="10px",
            background_color="#f7fafc",
            border_radius="10px",
            width="100%",
            margin_bottom="10px",
        ),
        class_name="no-print",
    )


def index():
    return rx.box(
        rx.container(
            search_bar(),
            rx.cond(
                State.error_msg != "",
                rx.callout(
                    State.error_msg,
                    icon="triangle_alert",
                    color_scheme="red",
                    margin_y="4",
                ),
            ),
            control_panel(),
            rx.tabs.root(
                rx.tabs.list(
                    rx.tabs.trigger("1. 전체 주문 목록", value="tab1", flex="1"),
                    rx.tabs.trigger("2. 주문별 포장", value="tab2", flex="1"),
                ),
                rx.tabs.content(total_picking_view(), value="tab1"),
                rx.tabs.content(individual_packing_view(), value="tab2"),
                default_value="tab1",
                margin_top="10px",
                width="100%",
            ),
            rx.html(
                """
            <style>
                .print-card { break-inside: avoid; page-break-inside: avoid; page-break-after: always; }
                @media print {
                    .no-print { display: none !important; }
                    body { background-color: white !important; }
                    .print-card { border: none !important; box-shadow: none !important; margin-bottom: 0 !important; }
                }
            </style>
            """
            ),
            max_width="800px",
            width="100%",
            margin_x="auto",
            padding="5px",
        ),
        width="100%",
        background_color="#fcfcfc",
        min_height="100vh",
    )


app = rx.App()
app.add_page(index)
