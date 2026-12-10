# PROJECT_CONTEXT.md

# Capstone Slackbot Agent

## 1. Project Overview

The **Capstone Slackbot Agent** is an autonomous, AI-powered *talk-to-your-data* agent designed to help users retrieve insights and answers from a database through natural-language questions.

The agent receives a user's question through Slack, interprets the request, generates the corresponding SQL query, retrieves the relevant information from a PostgreSQL database, and provides a clear and concise answer through Slack.

The main goal is to make data exploration more accessible by allowing users to interact with their data using natural language rather than writing SQL queries themselves.

## 2. System Scope

The system focuses on answering users' questions about data stored in a PostgreSQL database.

**In scope:**
- Receiving and parsing users' natural-language questions through Slack.
- Validating queries and identifying ambiguous or incomplete questions.
- Using PandasAI to interpret questions and generate SQL queries.
- Accessing the PostgreSQL database to retrieve relevant data.
- Handling errors and supporting recovery when problems occur.
- Generating clear, concise, and appropriately formatted answers.
- Using a semantic layer or data dictionary to provide context about the available data.

**Outside the current scope:**
- Data ingestion and database population.
- Database administration and schema management.
- Modifying or deleting database records.
- General-purpose Slack assistance unrelated to data analysis.

## 3. Architecture Summary

The architecture consists of three main subsystems: **Intake, Engine, and Output**. These subsystems interact with an external environment containing the semantic layer (or data dictionary) and the PostgreSQL database.

### 3.1 Intake Subsystem

The Intake subsystem is responsible for receiving and parsing the user's question. It contains two components:

- **Query validation mechanism:** Checks the incoming question to determine whether it can be processed.
- **Guardrail:** Prevents ambiguous or incomplete queries from proceeding without sufficient clarification.

### 3.2 Engine Subsystem

The Engine subsystem is responsible for processing the validated question through PandasAI.

- **Reasoner (PandasAI):** Interprets the user's question and generates the corresponding SQL query to retrieve the requested information from the PostgreSQL database.

The engine also relies on the external semantic layer or data dictionary, which provides context about the available data.

### 3.3 Output Subsystem

The Output subsystem is responsible for managing the results and delivering the final response. It contains three components:

- **Error handling and recovery mechanism:** Manages errors that may occur during processing and supports recovery.
- **Reasoner:** Interprets the retrieved results and writes a clear and concise answer to the user's question.
- **Output formatter (PandasAI):** Organizes and formats the output before it is delivered to the user.

### 3.4 External Environment

The external environment provides the data resources required by the agent:

- **Semantic layer or data dictionary:** Provides information and context about the database and its data.
- **PostgreSQL database:** Stores the data that the agent queries to answer users' questions.

## 4. Key Inputs and Outputs

**Inputs:**
- A natural-language question submitted by the user through Slack.
- Semantic information from the data dictionary or semantic layer.
- Data stored in the PostgreSQL database.

**Outputs:**
- A clear and concise answer addressing the user's question.
- An analysis based on information retrieved from the database.
- An appropriate error or recovery response when the request cannot be processed successfully.

The final answer is delivered to the user through Slack.

## 5. Design Rationale

The three-subsystem architecture separates the responsibilities of understanding the user's request, processing the data, and communicating the results.

The design supports the following user needs:

- **Accessibility:** Users can ask questions in natural language without needing SQL knowledge.
- **Query reliability:** Validation and guardrails help prevent ambiguous or incomplete requests from being processed.
- **Data-driven answers:** PandasAI translates natural-language questions into SQL queries, while PostgreSQL provides the underlying data.
- **Context-aware reasoning:** The semantic layer or data dictionary provides additional context to support the interpretation of database information.
- **Error resilience:** A dedicated error-handling and recovery mechanism addresses problems during processing.
- **Clear communication:** The output reasoner and formatter ensure that database results are presented in an understandable and concise way.

Overall, the architecture aims to provide an accessible and reliable conversational interface between users and their data through Slack.