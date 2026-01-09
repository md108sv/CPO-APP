"""
CPO Analytics Dashboard.

A Streamlit-based dashboard for visualising EV charger utilisation data.
"""

import os
from datetime import datetime, timedelta

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st
from sqlalchemy import create_engine, text

# Page config
st.set_page_config(
    page_title="UK EV Charger Analytics",
    page_icon="⚡",
    layout="wide",
    initial_sidebar_state="expanded",
)


@st.cache_resource
def get_database_connection():
    """Create database connection."""
    db_url = os.environ.get(
        "DATABASE_URL",
        "postgresql://cpo_user:cpo_password@localhost:5432/cpo_analytics",
    )
    return create_engine(db_url)


def load_cpo_summary() -> pd.DataFrame:
    """Load CPO summary statistics."""
    engine = get_database_connection()
    query = """
        SELECT
            c.name as cpo_name,
            c.slug,
            COUNT(DISTINCT s.id) as site_count,
            COUNT(DISTINCT e.id) as evse_count,
            COUNT(DISTINCT con.id) as connector_count,
            COALESCE(SUM(con.max_power_kw), 0) as total_power_kw,
            COUNT(DISTINCT con.id) FILTER (WHERE con.max_power_kw >= 100) as ultra_rapid_count,
            AVG(CASE WHEN con.current_status = 'available' THEN 1.0 ELSE 0.0 END) as current_availability
        FROM cpos c
        LEFT JOIN sites s ON s.cpo_id = c.id
        LEFT JOIN evses e ON e.site_id = s.id
        LEFT JOIN connectors con ON con.evse_id = e.id
        WHERE c.is_active = true
        GROUP BY c.id, c.name, c.slug
        ORDER BY connector_count DESC
    """
    return pd.read_sql(query, engine)


def load_utilisation_timeseries(
    days: int = 7,
    cpo_slug: str | None = None,
) -> pd.DataFrame:
    """Load hourly utilisation time series."""
    engine = get_database_connection()

    cpo_filter = ""
    if cpo_slug:
        cpo_filter = f"AND c.slug = '{cpo_slug}'"

    query = f"""
        SELECT
            hu.hour,
            c.name as cpo_name,
            AVG(hu.utilisation_rate) as utilisation_rate,
            AVG(hu.availability_rate) as availability_rate,
            AVG(hu.reliability_rate) as reliability_rate,
            SUM(hu.session_count) as session_count
        FROM hourly_utilisation hu
        JOIN connectors con ON con.id = hu.connector_id
        JOIN evses e ON e.id = con.evse_id
        JOIN sites s ON s.id = e.site_id
        JOIN cpos c ON c.id = s.cpo_id
        WHERE hu.hour >= NOW() - INTERVAL '{days} days'
        {cpo_filter}
        GROUP BY hu.hour, c.name
        ORDER BY hu.hour
    """
    return pd.read_sql(query, engine)


def load_site_utilisation(cpo_slug: str | None = None) -> pd.DataFrame:
    """Load site-level utilisation metrics."""
    engine = get_database_connection()

    cpo_filter = ""
    if cpo_slug:
        cpo_filter = f"AND c.slug = '{cpo_slug}'"

    query = f"""
        SELECT
            s.name as site_name,
            s.postcode,
            s.latitude,
            s.longitude,
            s.site_type,
            c.name as cpo_name,
            COUNT(DISTINCT con.id) as connector_count,
            COALESCE(AVG(du.avg_utilisation_rate), 0) as avg_utilisation,
            COALESCE(AVG(du.avg_availability_rate), 0) as avg_availability,
            COALESCE(AVG(du.avg_reliability_rate), 0) as avg_reliability,
            COALESCE(SUM(du.total_sessions), 0) as total_sessions
        FROM sites s
        JOIN cpos c ON c.id = s.cpo_id
        LEFT JOIN evses e ON e.site_id = s.id
        LEFT JOIN connectors con ON con.evse_id = e.id
        LEFT JOIN daily_utilisation du ON du.site_id = s.id
            AND du.date >= CURRENT_DATE - INTERVAL '7 days'
        WHERE 1=1 {cpo_filter}
        GROUP BY s.id, s.name, s.postcode, s.latitude, s.longitude, s.site_type, c.name
        HAVING COUNT(DISTINCT con.id) > 0
        ORDER BY avg_utilisation DESC
    """
    return pd.read_sql(query, engine)


def load_hourly_profile(cpo_slug: str | None = None) -> pd.DataFrame:
    """Load average utilisation by hour of day."""
    engine = get_database_connection()

    cpo_filter = ""
    if cpo_slug:
        cpo_filter = f"AND c.slug = '{cpo_slug}'"

    query = f"""
        SELECT
            EXTRACT(HOUR FROM hu.hour) as hour_of_day,
            EXTRACT(DOW FROM hu.hour) as day_of_week,
            AVG(hu.utilisation_rate) as avg_utilisation,
            AVG(hu.session_count) as avg_sessions
        FROM hourly_utilisation hu
        JOIN connectors con ON con.id = hu.connector_id
        JOIN evses e ON e.id = con.evse_id
        JOIN sites s ON s.id = e.site_id
        JOIN cpos c ON c.id = s.cpo_id
        WHERE hu.hour >= NOW() - INTERVAL '30 days'
        {cpo_filter}
        GROUP BY hour_of_day, day_of_week
        ORDER BY day_of_week, hour_of_day
    """
    return pd.read_sql(query, engine)


def load_current_status() -> pd.DataFrame:
    """Load current status distribution."""
    engine = get_database_connection()
    query = """
        SELECT
            c.name as cpo_name,
            con.current_status as status,
            COUNT(*) as count
        FROM connectors con
        JOIN evses e ON e.id = con.evse_id
        JOIN sites s ON s.id = e.site_id
        JOIN cpos c ON c.id = s.cpo_id
        WHERE con.max_power_kw >= 100
        GROUP BY c.name, con.current_status
        ORDER BY c.name, count DESC
    """
    return pd.read_sql(query, engine)


def main():
    """Main dashboard application."""
    st.title("UK Ultra-Rapid EV Charger Analytics")
    st.markdown("Analysis of public ultra-rapid (100kW+) charging infrastructure utilisation")

    # Sidebar filters
    st.sidebar.header("Filters")

    # Load CPO data for filter
    try:
        cpo_df = load_cpo_summary()
        cpo_options = ["All CPOs"] + cpo_df["cpo_name"].tolist()
        selected_cpo = st.sidebar.selectbox("Select CPO", cpo_options)
        cpo_slug = None
        if selected_cpo != "All CPOs":
            cpo_slug = cpo_df[cpo_df["cpo_name"] == selected_cpo]["slug"].iloc[0]
    except Exception as e:
        st.sidebar.error(f"Error loading CPO data: {e}")
        cpo_slug = None
        selected_cpo = "All CPOs"
        cpo_df = pd.DataFrame()

    time_range = st.sidebar.selectbox(
        "Time Range",
        ["Last 7 days", "Last 14 days", "Last 30 days"],
    )
    days = {"Last 7 days": 7, "Last 14 days": 14, "Last 30 days": 30}[time_range]

    # Main content
    tab1, tab2, tab3, tab4 = st.tabs([
        "Overview",
        "Utilisation Trends",
        "Site Analysis",
        "Load Profiles",
    ])

    with tab1:
        render_overview_tab(cpo_df)

    with tab2:
        render_utilisation_tab(days, cpo_slug)

    with tab3:
        render_site_tab(cpo_slug)

    with tab4:
        render_profile_tab(cpo_slug)


def render_overview_tab(cpo_df: pd.DataFrame):
    """Render the overview tab."""
    st.header("Network Overview")

    if cpo_df.empty:
        st.warning("No data available. Please ensure the database is populated.")
        return

    # KPI metrics
    col1, col2, col3, col4 = st.columns(4)

    with col1:
        st.metric(
            "Total CPOs",
            len(cpo_df),
        )
    with col2:
        st.metric(
            "Total Sites",
            int(cpo_df["site_count"].sum()),
        )
    with col3:
        st.metric(
            "Ultra-Rapid Connectors",
            int(cpo_df["ultra_rapid_count"].sum()),
        )
    with col4:
        total_power = cpo_df["total_power_kw"].sum() / 1000  # Convert to MW
        st.metric(
            "Total Capacity",
            f"{total_power:.1f} MW",
        )

    st.divider()

    # CPO comparison chart
    st.subheader("CPO Network Size Comparison")

    fig = px.bar(
        cpo_df.head(10),
        x="cpo_name",
        y="ultra_rapid_count",
        color="cpo_name",
        title="Ultra-Rapid Connector Count by CPO",
        labels={"ultra_rapid_count": "Connectors", "cpo_name": "CPO"},
    )
    fig.update_layout(showlegend=False)
    st.plotly_chart(fig, use_container_width=True)

    # Current status distribution
    st.subheader("Current Status Distribution")

    try:
        status_df = load_current_status()

        if not status_df.empty:
            fig = px.sunburst(
                status_df,
                path=["cpo_name", "status"],
                values="count",
                title="Current Connector Status by CPO",
                color="status",
                color_discrete_map={
                    "available": "#2ecc71",
                    "occupied": "#3498db",
                    "charging": "#3498db",
                    "out_of_service": "#e74c3c",
                    "offline": "#95a5a6",
                    "unknown": "#bdc3c7",
                },
            )
            st.plotly_chart(fig, use_container_width=True)
    except Exception as e:
        st.warning(f"Could not load status data: {e}")

    # CPO details table
    st.subheader("CPO Details")
    st.dataframe(
        cpo_df[[
            "cpo_name",
            "site_count",
            "evse_count",
            "connector_count",
            "ultra_rapid_count",
            "total_power_kw",
        ]].rename(columns={
            "cpo_name": "CPO",
            "site_count": "Sites",
            "evse_count": "EVSEs",
            "connector_count": "Connectors",
            "ultra_rapid_count": "Ultra-Rapid",
            "total_power_kw": "Total Power (kW)",
        }),
        hide_index=True,
        use_container_width=True,
    )


def render_utilisation_tab(days: int, cpo_slug: str | None):
    """Render the utilisation trends tab."""
    st.header("Utilisation Trends")

    try:
        df = load_utilisation_timeseries(days, cpo_slug)

        if df.empty:
            st.warning("No utilisation data available for the selected period.")
            return

        # Time series chart
        fig = px.line(
            df,
            x="hour",
            y="utilisation_rate",
            color="cpo_name",
            title="Utilisation Rate Over Time",
            labels={
                "hour": "Time",
                "utilisation_rate": "Utilisation Rate",
                "cpo_name": "CPO",
            },
        )
        fig.update_layout(yaxis_tickformat=".0%")
        st.plotly_chart(fig, use_container_width=True)

        # Availability and reliability
        col1, col2 = st.columns(2)

        with col1:
            fig = px.line(
                df,
                x="hour",
                y="availability_rate",
                color="cpo_name",
                title="Availability Rate (Uptime)",
            )
            fig.update_layout(yaxis_tickformat=".0%")
            st.plotly_chart(fig, use_container_width=True)

        with col2:
            fig = px.line(
                df,
                x="hour",
                y="reliability_rate",
                color="cpo_name",
                title="Reliability Rate",
            )
            fig.update_layout(yaxis_tickformat=".0%")
            st.plotly_chart(fig, use_container_width=True)

        # Session counts
        fig = px.bar(
            df.groupby("cpo_name")["session_count"].sum().reset_index(),
            x="cpo_name",
            y="session_count",
            title="Total Charging Sessions",
            labels={"cpo_name": "CPO", "session_count": "Sessions"},
        )
        st.plotly_chart(fig, use_container_width=True)

    except Exception as e:
        st.error(f"Error loading utilisation data: {e}")


def render_site_tab(cpo_slug: str | None):
    """Render the site analysis tab."""
    st.header("Site Analysis")

    try:
        df = load_site_utilisation(cpo_slug)

        if df.empty:
            st.warning("No site data available.")
            return

        # Site map
        st.subheader("Site Map")

        # Color by utilisation
        df["util_color"] = df["avg_utilisation"].apply(
            lambda x: "green" if x < 0.5 else "orange" if x < 0.8 else "red"
        )

        fig = px.scatter_mapbox(
            df,
            lat="latitude",
            lon="longitude",
            color="avg_utilisation",
            size="connector_count",
            hover_name="site_name",
            hover_data=["cpo_name", "postcode", "connector_count", "avg_utilisation"],
            color_continuous_scale="RdYlGn_r",
            zoom=5,
            center={"lat": 53.5, "lon": -1.5},
            title="Site Utilisation Map",
        )
        fig.update_layout(
            mapbox_style="open-street-map",
            height=600,
        )
        st.plotly_chart(fig, use_container_width=True)

        # Top/bottom sites
        col1, col2 = st.columns(2)

        with col1:
            st.subheader("Highest Utilisation Sites")
            top_sites = df.nlargest(10, "avg_utilisation")[[
                "site_name", "cpo_name", "connector_count", "avg_utilisation"
            ]]
            top_sites["avg_utilisation"] = top_sites["avg_utilisation"].apply(
                lambda x: f"{x:.1%}"
            )
            st.dataframe(top_sites, hide_index=True)

        with col2:
            st.subheader("Lowest Utilisation Sites")
            bottom_sites = df[df["avg_utilisation"] > 0].nsmallest(10, "avg_utilisation")[[
                "site_name", "cpo_name", "connector_count", "avg_utilisation"
            ]]
            bottom_sites["avg_utilisation"] = bottom_sites["avg_utilisation"].apply(
                lambda x: f"{x:.1%}"
            )
            st.dataframe(bottom_sites, hide_index=True)

        # Utilisation by site type
        st.subheader("Utilisation by Site Type")
        site_type_df = df.groupby("site_type").agg({
            "avg_utilisation": "mean",
            "site_name": "count",
        }).reset_index()
        site_type_df.columns = ["Site Type", "Avg Utilisation", "Count"]

        fig = px.bar(
            site_type_df,
            x="Site Type",
            y="Avg Utilisation",
            title="Average Utilisation by Site Type",
        )
        fig.update_layout(yaxis_tickformat=".0%")
        st.plotly_chart(fig, use_container_width=True)

    except Exception as e:
        st.error(f"Error loading site data: {e}")


def render_profile_tab(cpo_slug: str | None):
    """Render the load profile tab."""
    st.header("Load Profiles")

    try:
        df = load_hourly_profile(cpo_slug)

        if df.empty:
            st.warning("No profile data available.")
            return

        # Heatmap of utilisation by hour and day
        st.subheader("Weekly Utilisation Heatmap")

        pivot_df = df.pivot(
            index="day_of_week",
            columns="hour_of_day",
            values="avg_utilisation",
        )

        day_names = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]
        pivot_df.index = [day_names[int(i)] for i in pivot_df.index]

        fig = px.imshow(
            pivot_df,
            labels=dict(x="Hour of Day", y="Day of Week", color="Utilisation"),
            color_continuous_scale="RdYlGn_r",
            aspect="auto",
        )
        fig.update_layout(height=400)
        st.plotly_chart(fig, use_container_width=True)

        # Average hourly profile
        st.subheader("Average Daily Profile")
        hourly_avg = df.groupby("hour_of_day")["avg_utilisation"].mean().reset_index()

        fig = go.Figure()
        fig.add_trace(go.Scatter(
            x=hourly_avg["hour_of_day"],
            y=hourly_avg["avg_utilisation"],
            mode="lines+markers",
            fill="tozeroy",
            name="Utilisation",
        ))
        fig.update_layout(
            title="Average Utilisation by Hour of Day",
            xaxis_title="Hour",
            yaxis_title="Utilisation Rate",
            yaxis_tickformat=".0%",
        )
        st.plotly_chart(fig, use_container_width=True)

        # Weekday vs weekend
        st.subheader("Weekday vs Weekend Comparison")

        df["is_weekend"] = df["day_of_week"].isin([0, 6])
        weekend_df = df.groupby(["hour_of_day", "is_weekend"])["avg_utilisation"].mean().reset_index()
        weekend_df["period"] = weekend_df["is_weekend"].map({True: "Weekend", False: "Weekday"})

        fig = px.line(
            weekend_df,
            x="hour_of_day",
            y="avg_utilisation",
            color="period",
            title="Weekday vs Weekend Utilisation Profile",
            labels={"hour_of_day": "Hour", "avg_utilisation": "Utilisation"},
        )
        fig.update_layout(yaxis_tickformat=".0%")
        st.plotly_chart(fig, use_container_width=True)

    except Exception as e:
        st.error(f"Error loading profile data: {e}")


if __name__ == "__main__":
    main()
