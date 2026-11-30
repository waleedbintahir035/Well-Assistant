import streamlit as st

from server import MODEL, chat_response
from rag.indexer import ingest_document, store_uploaded_document
from rag.settings import DOCUMENTS_DIR
from rag.structured_store import get_active_document, list_documents, set_active_document


st.set_page_config(page_title="Local Llama Chat", page_icon="✳")
st.title("✳ Local Llama Chat")
st.caption(f"Private chat powered by Ollama · {MODEL}")

# Streamlit keeps this conversation in the current browser session's memory.
if "messages" not in st.session_state:
    st.session_state.messages = []

with st.sidebar:
    st.subheader("Your assistant")
    st.write(f"Model: `{MODEL}`")
    st.caption("Conversation history stays in this Streamlit session.")
    st.subheader("Well reports")
    st.caption("Upload a PDF or DOCX, then ask: “Extract the well data”.")
    uploaded_report = st.file_uploader("Add a PDF or DOCX report", type=["pdf", "docx"])
    if uploaded_report and st.button("Save and index report", use_container_width=True):
        try:
            saved = store_uploaded_document(uploaded_report.name, uploaded_report.getvalue())
            if saved["status"] == "duplicate_name":
                st.warning(saved["message"])
            else:
                # Even an identical existing upload may need a first or resumed index pass.
                source_path = saved.get("path") or (DOCUMENTS_DIR / saved["source_document"])
                set_active_document(source_path)
                with st.spinner("Extracting tables and indexing report locally…"):
                    outcome = ingest_document(source_path)
                st.success(f"{outcome['source_document']} — {outcome['status']}.")
        except Exception as error:
            st.error(f"Could not process the report: {error}")
    if st.button("New chat", use_container_width=True):
        st.session_state.messages = []
        st.rerun()

    st.subheader("Search mode")
    mode_label = st.radio(
        "How should answers be generated?",
        ["Smart search", "LLM search"],
        index=1,
        help=(
            "Smart search answers directly from the best retrieved report "
            "text, with no LLM call — fast and literal. LLM search lets the "
            "model read the retrieved evidence and write/explain the answer."
        ),
    )
    st.session_state.search_mode = "smart" if mode_label == "Smart search" else "llm"

    st.subheader("Indexed reports")
    documents = list_documents()
    if documents:
        active_name = get_active_document()
        for doc in documents:
            marker = "🟢" if doc["source_name"] == active_name else "⚪"
            status = "indexed" if doc["vector_indexed"] else "structured data only, not yet searchable by text"
            st.write(f"{marker} **{doc['source_name']}** — {status}")
        st.caption("🟢 = default report for a question that doesn't name one.")
    else:
        st.caption("No reports indexed yet — upload one above.")

# Streamlit reruns this file after interactions, so redraw earlier turns.
for message in st.session_state.messages:
    with st.chat_message(message["role"]):
        st.markdown(message["content"])

# Save the user's turn, then send all turns so Llama has conversation context.
if prompt := st.chat_input("Message Llama…"):
    st.session_state.messages.append({"role": "user", "content": prompt})
    with st.chat_message("user"):
        st.markdown(prompt)

    with st.chat_message("assistant"):
        with st.spinner("Thinking…"):
            status, response = chat_response(
                st.session_state.messages, st.session_state.get("search_mode", "llm")
            )
        if status == 200:
            st.markdown(response["message"])
            if response.get("download"):
                attachment = response["download"]
                st.download_button(
                    "Download complete JSON",
                    data=attachment["content"],
                    file_name=attachment["filename"],
                    mime=attachment.get("media_type", "application/json"),
                    use_container_width=True,
                )
            with st.expander("How the agent handled this request"):
                st.markdown("**Plan and execution**")
                for index, step in enumerate(response["plan"], start=1):
                    tool = step["tool"] or "No tool"
                    st.write(
                        f"{index}. {step['task']} — {tool} — {step['status']}"
                    )
                if response["self_check"]["passed"]:
                    st.success("Self-check passed: all planned tasks were completed.")
                else:
                    st.warning("Self-check found tasks that may be incomplete.")
                    for missing in response["self_check"]["missing"]:
                        st.write(f"- {missing}")
            st.session_state.messages.append(
                {"role": "assistant", "content": response["message"]}
            )
        else:
            st.error(response["error"])
