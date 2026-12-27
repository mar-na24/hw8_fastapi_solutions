import requests
import streamlit as st

API_URL = "http://127.0.0.1:8000"

st.set_page_config(page_title="Журнал оцінок (FastAPI)", layout="wide")
st.title("Журнал оцінок — клієнт Streamlit → FastAPI")

meta = requests.get(f"{API_URL}/api/meta", timeout=5).json()
students = {s["full_name"]: s["id"] for s in meta["students"]}
subjects = {sub["title"]: sub["id"] for sub in meta["subjects"]}

st.subheader("Додати оцінку")
with st.form("add_grade"):
    col1, col2, col3, col4 = st.columns([2, 2, 1, 2])
    student_name = col1.selectbox("Студент", list(students.keys()))
    subject_title = col2.selectbox("Предмет", list(subjects.keys()))
    score = col3.number_input("Бал", min_value=1, max_value=100, value=90)
    comment = col4.text_input("Коментар", value="")
    submitted = st.form_submit_button("Зберегти")
    if submitted:
        res = requests.post(
            f"{API_URL}/api/items",
            json={
                "student_id": students[student_name],
                "subject_id": subjects[subject_title],
                "score": int(score),
                "comment": comment,
            },
            timeout=5,
        )
        if res.status_code == 201:
            st.success("Оцінку додано")
            st.rerun()
        else:
            st.error(f"Помилка {res.status_code}: {res.text}")

st.subheader("Список оцінок")
rows = requests.get(f"{API_URL}/api/items", timeout=5).json()
st.dataframe(rows, use_container_width=True)

st.subheader("Оновити або видалити оцінку")
grade_id = st.number_input("ID оцінки", min_value=1, step=1)
new_score = st.number_input("Новий бал (PATCH)", min_value=1, max_value=100, value=95)
c1, c2 = st.columns(2)
if c1.button("Оновити бал"):
    res = requests.patch(f"{API_URL}/api/items/{int(grade_id)}", json={"score": int(new_score)}, timeout=5)
    st.info(f"Статус: {res.status_code}")
    st.rerun()
if c2.button("Видалити оцінку"):
    res = requests.delete(f"{API_URL}/api/items/{int(grade_id)}", timeout=5)
    st.info(f"Статус: {res.status_code}")
    st.rerun()
