# apps/loan/db_upload.py

import csv
import os
import sys
from datetime import datetime, date
from sqlalchemy.exc import IntegrityError
from flask import current_app # Flask 컨텍스트 내에서 앱 객체에 접근하기 위해 사용
from sqlalchemy import text # SQL 쿼리를 실행하기 위해 text 함수 임포트
from sqlalchemy.engine import Engine

# 모델 및 확장 기능 임포트
from apps.extensions import db
from apps.dbmodels import User, UserType
from apps.loan.dbmodels import (
    CustInfo, 
    FamilyInfo, 
    LoanApplicantInfo, 
    LoanDefaultAccount,
    IneligibleLoanModelFeaturesTarget
)

# ----------------- 설정 -----------------
# 현재 파일 (db_upload.py) 기준으로 'legacy' 폴더의 경로 설정
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CSV_DIR = os.path.join(BASE_DIR, 'legacy') 

CUST_INFO_CSV = os.path.join(CSV_DIR, 'mlops.cust_info.csv')
FAMILY_INFO_CSV = os.path.join(CSV_DIR, 'mlops.family_info.csv')
LOAN_APPLICANT_INFO_CSV = os.path.join(CSV_DIR, 'mlops.loan_applicant_info.csv')
LOAN_DEFAULT_ACCOUNT_CSV = os.path.join(CSV_DIR, 'mlops.loan_default_account.csv')

# ----------------- 유틸리티 함수 (CSV 업로드에 사용) -----------------

def parse_date(date_str: str) -> date:
    """날짜 문자열(YYYYMMDD)을 datetime.date 객체로 변환"""
    try:
        return datetime.strptime(date_str, '%Y%m%d').date()
    except ValueError as e:
        print(f"Error parsing date string '{date_str}': {e}")
        return None

def convert_to_int(value: str):
    """문자열을 정수로 변환하며, '\\N' 또는 공백 문자열은 None으로 처리"""
    if value in ('\\N', '', None):
        return None
    try:
        return int(value)
    except ValueError:
        # int() 변환 실패 시 경고 출력 및 None 반환 (선택 사항)
        print(f"경고: 정수 변환 실패 값 '{value}'. None으로 처리합니다.")
        return None

def read_unique_cust_ids(file_paths: list) -> set:
    """주어진 파일 경로에서 모든 고유한 cust_id를 추출"""
    unique_ids = set()
    
    csv_configs = [
        (CUST_INFO_CSV, 'cust_id'),
        (FAMILY_INFO_CSV, 'cust_id'),
        (LOAN_APPLICANT_INFO_CSV, 'cust_id'),
    ]

    for file_path, id_column in csv_configs:
        if file_path in file_paths:
            try:
                with open(file_path, mode='r', encoding='utf-8') as f:
                    reader = csv.DictReader(f)
                    for row in reader:
                        if row.get(id_column):
                            unique_ids.add(row[id_column])
            except FileNotFoundError:
                print(f"경고: 파일 {file_path}를 찾을 수 없습니다. 건너뜁니다.")
            except Exception as e:
                print(f"경고: 파일 {file_path} 처리 중 오류 발생 - {e}")
                
    return unique_ids

# ----------------- 헬퍼 함수: 날짜 리터럴 포맷팅 -----------------

def format_date_literal(date_str: str, db_type: str) -> str:
    """YYYYMMDD 문자열을 DB 타입에 맞는 날짜 리터럴로 변환"""
    if db_type == 'sqlite':
        # SQLite는 YYYY-MM-DD 저장 형식을 가정하고 리터럴을 생성
        dt = datetime.strptime(date_str, '%Y%m%d')
        return f"'{dt.strftime('%Y-%m-%d')}'"
    else:
        # MySQL/PostgreSQL은 함수(TO_DATE, STR_TO_DATE) 내부에서 YYYYMMDD 문자열이 필요
        return f"'{date_str}'"

# ----------------- 1단계: User 테이블 업로드 및 ID 매핑 -----------------

def upload_users_and_create_map(legacy_cust_ids: set) -> dict:
    """
    고유한 레거시 cust_id를 User 테이블에 삽입하고, 
    {레거시_cust_id: 새_user_id} 형태의 맵을 생성
    """
    user_id_map = {}
    print(f"--- 1단계: User 테이블에 {len(legacy_cust_ids)}명의 사용자 생성 ---")

    for legacy_id in sorted(list(legacy_cust_ids)):
        existing_user = User.query.filter_by(username=f"legacy_{legacy_id}").first()
        if existing_user:
            user_id_map[legacy_id] = existing_user.id
            continue

        new_user = User(
            username=f"legacy_{legacy_id}",
            email=f"legacy_{legacy_id}@example.com",
            user_type=UserType.USER
        )
        new_user.password = 'temp_password_1234'
        
        db.session.add(new_user)
        try:
            db.session.flush()
            user_id_map[legacy_id] = new_user.id
        except IntegrityError as e:
            db.session.rollback()
            print(f"오류: 사용자 {legacy_id} 생성 실패 - {e}")
            continue
    
    db.session.commit()
    print("--- 1단계 완료: User 테이블 생성 및 ID 매핑 완료 ---")
    return user_id_map

# ----------------- 2단계: LoanDefaultAccount 업로드 -----------------

def upload_loan_default_account():
    """LoanDefaultAccount 데이터를 DB에 업로드"""
    print("\n--- 2단계: LoanDefaultAccount 업로드 시작 ---")
    count = 0
    
    try:
        with open(LOAN_DEFAULT_ACCOUNT_CSV, mode='r', encoding='utf-8') as f:
            reader = csv.DictReader(f)
            for row in reader:
                reg_date = parse_date(row['registration_date'])
                if reg_date is None: continue

                account = LoanDefaultAccount(
                    loan_account_id=row['loan_account_id'],
                    registration_date=reg_date,
                    registration_time=row['registration_time'],
                    loan_default=row['loan_default']
                )
                db.session.add(account)
                count += 1
            
        db.session.commit()
        print(f"--- 2단계 완료: LoanDefaultAccount {count}개 업로드 성공 ---")
    except FileNotFoundError:
        print(f"오류: {LOAN_DEFAULT_ACCOUNT_CSV} 파일을 찾을 수 없습니다.")
    except IntegrityError as e:
        db.session.rollback()
        print(f"오류: LoanDefaultAccount 업로드 실패 - {e}")
    except Exception as e:
        db.session.rollback()
        print(f"예상치 못한 오류: {e}")

# ----------------- 3단계: CustInfo 업로드 -----------------

def upload_cust_info(user_id_map):
    """CustInfo 데이터를 DB에 업로드"""
    print("\n--- 3단계: CustInfo 업로드 시작 ---")
    count = 0
    
    try:
        with open(CUST_INFO_CSV, mode='r', encoding='utf-8') as f:
            reader = csv.DictReader(f)
            for row in reader:
                legacy_cust_id = row['cust_id']
                new_user_id = user_id_map.get(legacy_cust_id) 
                
                if new_user_id is None:
                    print(f"경고: 레거시 ID {legacy_cust_id}에 매핑된 User ID가 없습니다. 건너뜀.")
                    continue

                base_dt = parse_date(row['base_dt'])
                if base_dt is None: continue

                cust = CustInfo(
                    base_dt=base_dt,
                    cust_id=new_user_id, # 변환된 Integer ID 사용
                    gender=row['gender'],
                    married=row['married'],
                    education=row['education'],
                    self_employed=row['self_employed']
                )
                db.session.add(cust)
                count += 1

        db.session.commit()
        print(f"--- 3단계 완료: CustInfo {count}개 업로드 성공 ---")
    except FileNotFoundError:
        print(f"오류: {CUST_INFO_CSV} 파일을 찾을 수 없습니다.")
    except IntegrityError as e:
        db.session.rollback()
        print(f"오류: CustInfo 업로드 실패 - {e}")
    except Exception as e:
        db.session.rollback()
        print(f"예상치 못한 오류: {e}")
        
# ----------------- 4단계: FamilyInfo 업로드 -----------------

def upload_family_info(user_id_map):
    """FamilyInfo 데이터를 DB에 업로드"""
    print("\n--- 4단계: FamilyInfo 업로드 시작 ---")
    count = 0
    
    try:
        with open(FAMILY_INFO_CSV, mode='r', encoding='utf-8') as f:
            reader = csv.DictReader(f)
            for row in reader:
                legacy_cust_id = row['cust_id']
                new_user_id = user_id_map.get(legacy_cust_id) 
                
                if new_user_id is None:
                    print(f"경고: 레거시 ID {legacy_cust_id}에 매핑된 User ID가 없습니다. 건너뜀.")
                    continue

                base_dt = parse_date(row['base_dt'])
                if base_dt is None: continue

                family = FamilyInfo(
                    base_dt=base_dt,
                    cust_id=new_user_id, # 변환된 Integer ID 사용
                    family_cust_id=row['family_cust_id'],
                    living_together=row['living_together']
                )
                db.session.add(family)
                count += 1

        db.session.commit()
        print(f"--- 4단계 완료: FamilyInfo {count}개 업로드 성공 ---")
    except FileNotFoundError:
        print(f"오류: {FAMILY_INFO_CSV} 파일을 찾을 수 없습니다.")
    except IntegrityError as e:
        db.session.rollback()
        print(f"오류: FamilyInfo 업로드 실패 - {e}")
    except Exception as e:
        db.session.rollback()
        print(f"예상치 못한 오류: {e}")
        
# ----------------- 5단계: LoanApplicantInfo 업로드 -----------------

def upload_loan_applicant_info(user_id_map):
    """LoanApplicantInfo 데이터를 DB에 업로드"""
    print("\n--- 5단계: LoanApplicantInfo 업로드 시작 ---")
    count = 0
    
    try:
        with open(LOAN_APPLICANT_INFO_CSV, mode='r', encoding='utf-8') as f:
            reader = csv.DictReader(f)
            for row in reader:
                legacy_cust_id = row['cust_id']
                new_user_id = user_id_map.get(legacy_cust_id)
                
                if new_user_id is None:
                    print(f"경고: 레거시 ID {legacy_cust_id}에 매핑된 User ID가 없습니다. 건너뜀.")
                    continue

                applicant_date = parse_date(row['applicant_date'])
                if applicant_date is None: continue
                
                # BigInteger 필드는 int()로 변환하며, NULL 값(\N) 처리
                # DECIMAL 필드는 float()로 변환하며, NULL 값(\N) 처리
                applicant = LoanApplicantInfo(
                    applicant_id=row['applicant_id'],
                    applicant_date=applicant_date,
                    applicant_time=row['applicant_time'],
                    cust_id=new_user_id, # 변환된 Integer ID 사용
                    
                    # NULL 값 처리 로직 적용 (convert_to_int 함수 사용)
                    applicant_income=convert_to_int(row['applicant_income']),
                    coapplicant_income=convert_to_int(row['coapplicant_income']),
                    
                    # Credit History (float/decimal) NULL 처리
                    credit_history=float(row['credit_history']) if row['credit_history'] not in ('\\N', '') else None,
                    
                    property_area=row['property_area'],
                    
                    # NULL 값 처리 로직 적용 (convert_to_int 함수 사용)
                    loan_amount=convert_to_int(row['loan_amount']),
                    loan_amount_term=convert_to_int(row['loan_amount_term']),
                    
                    loan_account_id=row['loan_account_id']
                )
                db.session.add(applicant)
                count += 1

        db.session.commit()
        print(f"--- 5단계 완료: LoanApplicantInfo {count}개 업로드 성공 ---")
    except FileNotFoundError:
        print(f"오류: {LOAN_APPLICANT_INFO_CSV} 파일을 찾을 수 없습니다.")
    except IntegrityError as e:
        db.session.rollback()
        print(f"오류: LoanApplicantInfo 업로드 실패 - {e}")
    except Exception as e:
        db.session.rollback()
        print(f"예상치 못한 오류: {e}")

# ----------------- 6단계: Features Target 데이터 삽입 (DB Type 분리) -----------------

def get_db_type(engine: Engine) -> str:
    """SQLAlchemy 엔진을 기반으로 DB 유형 문자열을 반환"""
    # SQLite, postgresql, mysql
    return engine.dialect.name

def get_sql_statements(db_type: str) -> list:
    """DB 유형에 맞는 다단계 SQL 쿼리 목록을 반환"""
    
    # --- 스키마 이름 처리 ---
    if db_type in ('postgresql', 'mysql'):
        SCHEMA_NAME = "mlops"
        TEMP_SCHEMA_NAME = "temp"
        SCHEMA_DOT = f"{SCHEMA_NAME}."
        TEMP_SCHEMA_DOT = f"{TEMP_SCHEMA_NAME}."
    elif db_type == 'sqlite':
        SCHEMA_NAME = ""
        TEMP_SCHEMA_NAME = "temp" 
        SCHEMA_DOT = "" 
        TEMP_SCHEMA_DOT = f"{TEMP_SCHEMA_NAME}."
    else:
        raise NotImplementedError(f"DB Type {db_type} is not supported for this complex query.")
    
    # 0. 임시 테이블 정리 (공통)
    sql_statements = [
        f"DROP TABLE IF EXISTS {TEMP_SCHEMA_DOT}ineligible_loan_model_features_01;",
        f"DROP TABLE IF EXISTS {TEMP_SCHEMA_DOT}ineligible_loan_model_features_02;",
        f"DROP TABLE IF EXISTS {TEMP_SCHEMA_DOT}ineligible_loan_model_features;",
        f"DROP TABLE IF EXISTS {TEMP_SCHEMA_DOT}ineligible_loan_model_target;",
    ]

    # --- DB별 함수 및 문법 정의 ---
    if db_type == 'postgresql':
        DATE_TO_DATE_CONV = 'TO_DATE(a.applicant_date, \'YYYYMMDD\')'
        DATE_ADD_FUNC = 'TO_DATE(a.applicant_date, \'YYYYMMDD\') + interval \'89 days\''
        DATE_FORMAT_YM = 'TO_CHAR(a.applicant_date, \'YYYYMM\')'
        CAST_AS_CHAR = 'CAST(COUNT(b.family_cust_id) AS VARCHAR)'
        TRUNCATE_TABLE = f"TRUNCATE TABLE {IneligibleLoanModelFeaturesTarget.__tablename__} RESTART IDENTITY;"
    elif db_type == 'mysql':
        DATE_TO_DATE_CONV = 'STR_TO_DATE(a.applicant_date, \'%Y%m%d\')'
        DATE_ADD_FUNC = 'DATE_ADD(STR_TO_DATE(a.applicant_date, \'%Y%m%d\'), INTERVAL 89 DAY)'
        DATE_FORMAT_YM = 'DATE_FORMAT(STR_TO_DATE(a.applicant_date, \'%Y%m%d\'), \'%Y%m\')'
        CAST_AS_CHAR = 'CAST(COUNT(b.family_cust_id) AS CHAR)'
        TRUNCATE_TABLE = f"TRUNCATE TABLE {IneligibleLoanModelFeaturesTarget.__tablename__};"
    elif db_type == 'sqlite':
        # SQLite 문법 (컬럼은 YYYY-MM-DD, 리터럴은 포매팅 함수 사용)
        DATE_TO_DATE_CONV = 'a.applicant_date' 
        DATE_ADD_FUNC = 'DATE(a.applicant_date, \'+89 days\')' 
        DATE_FORMAT_YM = 'SUBSTR(a.applicant_date, 1, 7) || SUBSTR(a.applicant_date, 9, 2)' # YYYY-MM-DD에서 YYYYMM 추출 (Substr로 YYYY-MM-DD의 '-'를 제거하지 않기 위해 복잡한 처리)
        CAST_AS_CHAR = 'CAST(COUNT(b.family_cust_id) AS TEXT)'
        TRUNCATE_TABLE = f"DELETE FROM {IneligibleLoanModelFeaturesTarget.__tablename__};"
    
    # 공통 날짜 리터럴 정의 (DB 타입에 따라 포맷이 결정됨)
    START_DATE_LITERAL = format_date_literal('20230601', db_type)
    END_DATE_LITERAL = format_date_literal('20231130', db_type)
    
    # --- SQL Statements (수정된 날짜 리터럴 적용 및 컬럼 참조 명확화) ---
    
    # 1. 특징 변수 추출 (신청인, 고객 정보 - 최신 데이터 반영)
    sql_statements.append(f"""
    CREATE TABLE {TEMP_SCHEMA_DOT}ineligible_loan_model_features_01 AS
    WITH FilteredApplicants AS (
        SELECT applicant_id, cust_id, applicant_date, applicant_income, coapplicant_income, credit_history, property_area, loan_amount_term
        FROM {SCHEMA_DOT}loan_applicant_info
        WHERE applicant_date BETWEEN {START_DATE_LITERAL} AND {END_DATE_LITERAL} -- 💡 수정: applicant_date 컬럼 참조 및 포맷팅된 리터럴 사용
    ),
    RankedCustInfo AS (
        SELECT
            b.*,
            a.applicant_id,
            ROW_NUMBER() OVER (PARTITION BY a.applicant_id ORDER BY b.base_dt DESC) as rn
        FROM
            FilteredApplicants a
        LEFT JOIN 
            {SCHEMA_DOT}cust_info b ON a.cust_id = b.cust_id AND a.applicant_date >= b.base_dt
    )
    SELECT 
        a.applicant_id, a.cust_id, b.gender, b.married, b.education, b.self_employed,
        a.applicant_income, a.coapplicant_income, a.loan_amount_term, a.credit_history, a.property_area
    FROM 
        FilteredApplicants a
    LEFT JOIN 
        RankedCustInfo b ON a.applicant_id = b.applicant_id AND b.rn = 1;
    """)

    # 2. 가족관련 피처 생성 (LEFT JOIN으로 누락 방지)
    sql_statements.append(f"""
    CREATE TABLE {TEMP_SCHEMA_DOT}ineligible_loan_model_features_02 AS
    SELECT
        a.cust_id,
        CASE 
            WHEN COUNT(b.family_cust_id) >= 3 THEN '3+'
            WHEN COUNT(b.family_cust_id) = 0 THEN '0'
            ELSE {CAST_AS_CHAR}
        END AS family_dependents
    FROM 
        {SCHEMA_DOT}loan_applicant_info a
    LEFT JOIN 
        {SCHEMA_DOT}family_info b ON a.cust_id = b.cust_id AND a.applicant_date = b.base_dt 
    WHERE 
        a.applicant_date BETWEEN {START_DATE_LITERAL} AND {END_DATE_LITERAL}
    GROUP BY 
        a.cust_id;
    """)

    # 3. 피처 합치기 (이전과 동일)
    sql_statements.append(f"""
    CREATE TABLE {TEMP_SCHEMA_DOT}ineligible_loan_model_features AS
    SELECT 
        a.applicant_id, a.gender, a.married, b.family_dependents, a.education, a.self_employed,
        a.applicant_income, a.coapplicant_income, a.loan_amount_term, a.credit_history, a.property_area
    FROM 
        {TEMP_SCHEMA_DOT}ineligible_loan_model_features_01 a 
    LEFT OUTER JOIN
        {TEMP_SCHEMA_DOT}ineligible_loan_model_features_02 b ON (a.cust_id = b.cust_id);
    """)

    # 4. 타겟 (답안지) 생성 (90일 이내 연체 로직 유지)
    sql_statements.append(f"""
    CREATE TABLE {TEMP_SCHEMA_DOT}ineligible_loan_model_target AS
    SELECT 
        a.applicant_id,
        {DATE_FORMAT_YM} AS base_ym,
        CASE 
            WHEN b.loan_account_id IS NOT NULL 
                 AND b.registration_date BETWEEN a.applicant_date
                                                                                               AND {DATE_ADD_FUNC.replace('a.applicant_date', 'a.applicant_date')}
            THEN 'Loan Default'
            ELSE 'Creditworthy'
        END AS loan_status
    FROM 
        {SCHEMA_DOT}loan_applicant_info a 
    LEFT OUTER JOIN
        (SELECT loan_account_id, registration_date, loan_default FROM {SCHEMA_DOT}loan_default_account WHERE loan_default = 'Yes') b 
        ON (b.loan_account_id = a.loan_account_id)
    WHERE 
        a.applicant_date BETWEEN {START_DATE_LITERAL} AND {END_DATE_LITERAL};
    """)
    
    # 5. 최종 테이블에 데이터 삽입 (이전과 동일)
    sql_statements.append(f"""
    INSERT INTO {IneligibleLoanModelFeaturesTarget.__tablename__} (
        base_ym, applicant_id, gender, married, family_dependents, education, self_employed, 
        applicant_income, coapplicant_income, loan_amount_term, credit_history, property_area, loan_status
    )
    SELECT 
        b.base_ym, a.applicant_id, a.gender, a.married, a.family_dependents, a.education, a.self_employed,
        a.applicant_income, a.coapplicant_income, a.loan_amount_term, a.credit_history, a.property_area, b.loan_status
    FROM 
        {TEMP_SCHEMA_DOT}ineligible_loan_model_features a 
    LEFT OUTER JOIN
        {TEMP_SCHEMA_DOT}ineligible_loan_model_target b ON (a.applicant_id = b.applicant_id);
    """)

    return TRUNCATE_TABLE, sql_statements

def populate_loan_features_target():
    """
    데이터베이스 유형에 맞는 SQL을 선택하여 Features Target 테이블에 데이터를 채웁니다.
    """
    print("\n--- 6단계: IneligibleLoanModelFeaturesTarget 데이터 삽입 시작 (DB 호환) ---")

    db_type = get_db_type(db.engine)
    print(f"현재 데이터베이스 유형: {db_type}")
    
    try:
        TRUNCATE_TABLE, sql_statements = get_sql_statements(db_type)
    except NotImplementedError as e:
        print(f"오류: {e}")
        return

    # 1. 초기 정리: 최종 테이블 비우기
    try:
        db.session.execute(text(TRUNCATE_TABLE))
        db.session.commit()
        print("기존 IneligibleLoanModelFeaturesTarget 테이블 데이터 삭제 완료.")
    except Exception as e:
        db.session.rollback()
        print(f"TRUNCATE 실패: {e}. 다음 단계로 진행합니다.")
    
    # 2. 다단계 SQL 쿼리 순차 실행
    total_steps = len(sql_statements)
    for idx, sql_stmt in enumerate(sql_statements):
        try:
            # print(f"\n--- Executing Step {idx+1}/{total_steps} ---")
            # print(sql_stmt)
            db.session.execute(text(sql_stmt))
            db.session.commit()
        except Exception as e:
            db.session.rollback()
            print(f"\n오류: SQL Step {idx+1}/{total_steps} 실행 중 실패 - {e}")
            print("프로세스를 중단합니다.")
            return

    # 최종 삽입된 레코드 수는 최종 INSERT 쿼리 직후에 확인해야 하나,
    # 여기서는 편의상 성공 메시지만 출력합니다.
    print("--- 6단계 완료: Features Target 데이터 삽입 성공 ---")

# ----------------- 메인 실행 로직 -----------------

def run_db_upload():
    """데이터베이스 업로드 전체 과정을 실행하는 메인 함수"""
    # current_app을 사용하여 Flask 앱 컨텍스트 내에서 실행됨을 가정
    
    print("==============================================")
    print("      CSV Legacy Data Upload Start")
    print("==============================================")

    # 0. 필요한 모든 레거시 cust_id 추출
    all_csv_paths = [CUST_INFO_CSV, FAMILY_INFO_CSV, LOAN_APPLICANT_INFO_CSV]
    legacy_cust_ids = read_unique_cust_ids(all_csv_paths)
    
    if not legacy_cust_ids:
        print("CSV 파일에서 추출된 고유한 cust_id가 없습니다. 경로를 확인하세요.")
        return

    # 1. User 테이블 업로드 및 매핑 생성
    user_id_map = upload_users_and_create_map(legacy_cust_ids)

    if not user_id_map:
        print("User ID 매핑 테이블 생성에 실패했습니다. 다음 단계를 건너뜁니다.")
        return

    # 2. LoanDefaultAccount 업로드 (User ID와 독립적)
    upload_loan_default_account()

    # 3. CustInfo 업로드 (User ID 종속)
    upload_cust_info(user_id_map)

    # 4. FamilyInfo 업로드 (User ID 종속)
    upload_family_info(user_id_map)

    # 5. LoanApplicantInfo 업로드 (User ID 및 LoanDefaultAccount 종속)
    upload_loan_applicant_info(user_id_map)

    # 6. Features Target 생성 및 삽입
    with current_app.app_context(): # 안전한 실행을 위해 context 재확인
        populate_loan_features_target() 
    
    print("\n--- 모든 CSV 데이터 및 Features Target 생성 프로세스 완료 ---")
        
# 스크립트를 직접 실행하는 경우 (Flask 쉘/커맨드라인에서 호출됨)
if __name__ == '__main__':
    # 이 부분은 실제 Flask 앱을 생성하고 컨텍스트를 설정하는 
    # 'run.py' 또는 'manage.py' 파일에서 호출되어야 합니다.
    print("이 스크립트는 Flask 애플리케이션 컨텍스트 내에서 'run_db_upload()' 함수를 통해 실행되어야 합니다.")
    print("아래 3번 항목의 실행 방법을 참고하십시오.")